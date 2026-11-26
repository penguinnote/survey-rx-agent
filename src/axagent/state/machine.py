"""코드로 만든 상태 기계.

파이프라인 = 단계(Step) 목록. 각 단계의 handler가 StepResult를 돌려주면 러너가 다음으로 넘어간다.

- 단계 결과(산출물)와 다음 단계 이동은 한 트랜잭션으로 저장 → 어디서 끊겨도 마지막 완료 단계 다음부터 재개
- requires_approval 단계는 handler 실행 후 사람 승인을 기다린다 (설문 배포, 액션 실행 등)
- 반려되면 on_reject 단계로 돌아가고, 반려 사유는 'feedback:<단계>' 산출물로 남는다
- 단계별 최대 방문 횟수로 검토-수정 무한 반복을 막는다

    pipe = Pipeline("demo", [Step("ingest", ingest), Step("plan", plan, requires_approval=True)])
    runner = Runner(store, llm, {"demo": pipe})
    run_id = runner.start("demo")
    runner.run(run_id)          # 승인 대기에서 멈춤
    runner.approve(run_id)      # 승인 후 이어서 실행
"""

from __future__ import annotations

import json
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel

from axagent.state.store import Store

Outcome = Literal["next", "goto", "wait", "done"]


@dataclass
class StepResult:
    outcome: Outcome = "next"
    goto: str | None = None
    artifacts: dict[str, Any] = field(default_factory=dict)
    message: str = ""
    approval_summary: str = ""   # 승인 요청 화면에 보여 줄 요약
    auto_approve: str = ""       # 비어 있지 않으면 승인 단계를 승인된 것으로 기록하고 넘어감(9부 매핑 틀 자동 적용). 값은 승인한 쪽

    @classmethod
    def next(cls, message: str = "", **artifacts: Any) -> StepResult:
        return cls("next", artifacts=artifacts, message=message)

    @classmethod
    def go(cls, step: str, message: str = "", **artifacts: Any) -> StepResult:
        return cls("goto", goto=step, artifacts=artifacts, message=message)

    @classmethod
    def wait(cls, summary: str, **artifacts: Any) -> StepResult:
        """handler가 스스로 사람 확인이 필요하다고 판단할 때 (예: 매핑 신뢰도가 낮음)."""
        return cls("wait", artifacts=artifacts, approval_summary=summary)

    @classmethod
    def finish(cls, message: str = "", **artifacts: Any) -> StepResult:
        return cls("done", artifacts=artifacts, message=message)


# 평가 전용 자료. 평가 단계(evaluate)만 읽는다. 평가 기간 회사 문서에서 뽑은 사례, 평가 회차 원인 코드, 평가 입력과 결과
EVAL_ONLY_KEYS = frozenset({"eval_cases", "eval_cause_codes", "eval_input", "eval_report"})


class Context:
    """handler에 넘기는 실행 문맥. 산출물 읽기/쓰기와 LLM 접근을 제공한다.

    put()은 바로 저장하지 않고 모아 두었다가, handler가 끝까지 성공하면 단계 결과와 한 트랜잭션으로 저장한다.
    handler가 중간에 실패하면 모아 둔 값은 버려진다.
    """

    def __init__(self, run_id: str, step: str, store: Store, llm: Any, config: dict[str, Any],
                 use_cache: bool = True):
        self.run_id = run_id
        self.step = step
        self.store = store
        self.llm = llm
        self.config = config
        self.use_cache = use_cache
        self.pending: dict[str, Any] = {}
        self._masker: Any = None
        self._masker_lock = threading.Lock()

    def get(self, key: str, schema: type[BaseModel] | None = None, default: Any = None) -> Any:
        # 평가 전용 자료(평가 기간 사례, 평가 회차 원인 코드, 평가 결과)는 평가 단계만 읽는다. 앞 단계가 읽으면 오류(D5)
        if key in EVAL_ONLY_KEYS and self.step != "evaluate":
            raise PermissionError(f"'{key}'는 평가 전용 자료라 {self.step} 단계에서 읽을 수 없습니다")
        if key in self.pending:  # 같은 handler 안에서 쓴 값을 바로 읽을 수 있게
            v = self.pending[key]
            if v is None:
                return default
            data = json.loads(v.model_dump_json() if isinstance(v, BaseModel) else json.dumps(v, ensure_ascii=False, default=str))
            return schema.model_validate(data) if schema else data
        v = self.store.get(self.run_id, key, schema=schema, default=default)
        return default if v is None else v

    def put(self, key: str, value: Any) -> None:
        self.pending[key] = value

    def feedback(self, step: str | None = None) -> str | None:
        """이 단계(또는 지정 단계)에 남은 반려 사유. 그 단계가 성공하면 지워진다."""
        return self.get(f"feedback:{step or self.step}")

    def log(self, message: str) -> None:
        self.store.event(self.run_id, self.step, "log", message)

    def masker(self) -> Any:
        """이 실행의 가림기. 표준 테이블을 만들 때 모은 실제 이름, 주소, 상호 사전(vocabulary)을 쓴다."""
        # 처음 부르는 곳이 동시에 도는 묶음(카드 B2B와 B2C 등)일 수 있어 한 번만 만든다. 잠금 없이 두 스레드가 같이 만들며
        # 저장소를 같이 읽다가 시연 씨앗이 가끔 카드 단계에서 실패했다(11/22 16부, 결정성 시험 30번 중 1번 꼴의 원인)
        if self._masker is None:
            with self._masker_lock:
                if self._masker is None:
                    from axagent.boundary.masker import Masker, Vocabulary

                    self._masker = Masker(Vocabulary.from_json(self.get("vocabulary")))
        return self._masker

    def structured(self, schema: type[BaseModel], *, system: str, user: str, **kw: Any) -> Any:
        """LLM 한 번 호출. 보내기 전에 사용자 글을 가리고, <data> 태그가 있으면 데이터 규칙을 시스템 지시에 붙인다."""
        from axagent.boundary.quoting import with_data_rule

        kw.setdefault("use_cache", self.use_cache)
        task = kw.pop("task", None) or self.step     # 다른 단계의 일을 대신 부를 때(검토에서 다시 고르기, 다시 쓰기) 그 단계 설정으로
        user = self.masker().mask_text(user)
        if "<data" in user:
            system = with_data_rule(system)
        return self.llm.structured(schema, system=system, user=user, task=task, run_id=self.run_id, **kw)


Handler = Callable[[Context], StepResult | None]


@dataclass
class Step:
    name: str
    handler: Handler
    requires_approval: bool = False
    on_reject: str | None = None          # 반려 시 돌아갈 단계 (None이면 같은 단계 재실행)
    max_visits: int = 5                   # 완료 횟수 기준. 실패한 시도는 세지 않는다
    llm_cache: bool = True                # 판정 단계(검토 등)는 False로 둬 같은 반려가 캐시로 반복되지 않게
    description: str = ""
    enabled: Callable[[dict[str, Any]], bool] | None = None   # 데이터 모드에 따라 건너뛰기
    approver: str | None = None           # 승인 단계를 맡는 역할 (데이터 담당자, 영업 담당자, 영업 팀장)
    stage: str = ""                       # 화면에 묶어 보여 줄 워크플로우 단계 (예: 0단계 데이터 준비)
    quiet_when_off: bool = False          # 24부: 꺼져 있으면 건너뜀 기록도 남기지 않고 회차 진행판에도 보이지 않음(섹터 단계)


@dataclass
class Pipeline:
    name: str
    steps: list[Step]

    def __post_init__(self) -> None:
        names = [s.name for s in self.steps]
        if len(names) != len(set(names)):
            raise ValueError(f"단계 이름 중복: {names}")
        self._index = {s.name: i for i, s in enumerate(self.steps)}
        for s in self.steps:
            if s.on_reject and s.on_reject not in self._index:
                raise ValueError(f"{s.name}.on_reject={s.on_reject} 단계가 없습니다")

    def step(self, name: str) -> Step:
        return self.steps[self._index[name]]

    def after(self, name: str) -> str | None:
        i = self._index[name] + 1
        return self.steps[i].name if i < len(self.steps) else None

    def has(self, name: str) -> bool:
        return name in self._index


class StepLimitExceeded(RuntimeError):
    pass


class RunLocked(RuntimeError):
    """다른 곳(화면의 작업자나 터미널)에서 같은 실행을 진행 중이다."""


class Runner:
    def __init__(self, store: Store, llm: Any, pipelines: dict[str, Pipeline]):
        self.store = store
        self.llm = llm
        self.pipelines = pipelines

    # ------------------------------------------------------------------ public API

    def start(self, pipeline: str, config: dict[str, Any] | None = None, run_id: str | None = None) -> str:
        pipe = self.pipelines[pipeline]
        return self.store.create_run(pipeline, config, first_step=pipe.steps[0].name, run_id=run_id)

    def run(self, run_id: str, max_steps: int = 100, owner: str = "runner") -> dict[str, Any]:
        """승인 대기, 실패, 완료 중 하나에 닿을 때까지 진행한다. 실패한 실행도 다시 부르면 재개된다.

        실행 잠금을 잡고 돈다. 다른 프로세스가 같은 실행을 진행 중이면 RunLocked.
        """
        if not self.store.acquire_lock(run_id, owner):
            holder = self.store.lock_holder(run_id) or {}
            raise RunLocked(f"{run_id}는 다른 곳({holder.get('owner', '?')}, pid {holder.get('pid', '?')})에서 진행 중입니다")
        try:
            return self._run(run_id, max_steps)
        finally:
            self.store.release_lock(run_id)

    def _run(self, run_id: str, max_steps: int) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        pipe = self.pipelines[run["pipeline"]]
        if run["status"] == "done":
            return run
        if run["status"] == "waiting_approval" and self.store.pending_approval(run_id):
            return run
        if run["status"] == "failed":
            self.store.event(run_id, run["current_step"], "resumed", "실패 지점부터 재개")
        self.store.update_run(run_id, status="running", error=None)

        for _ in range(max_steps):
            run = self.store.get_run(run_id)
            step_name = run["current_step"]
            if step_name is None:
                self.store.update_run(run_id, status="done")
                self.store.event(run_id, None, "done")
                break
            step = pipe.step(step_name)

            if step.enabled is not None and not step.enabled(run["config"]):
                if not step.quiet_when_off:     # 섹터 단계는 켜지 않은 실행에서 흔적을 남기지 않는다(예전 실행과 같게)
                    self.store.event(run_id, step_name, "skipped", "데이터 모드에 해당 없음")
                self.store.update_run(run_id, current_step=pipe.after(step_name))
                continue

            done_visits = self.store.visits(run_id, step_name)
            if done_visits >= step.max_visits:
                msg = f"{step_name} 단계가 최대 방문 횟수({step.max_visits})를 넘었습니다"
                self.store.update_run(run_id, status="failed", error=msg)
                self.store.event(run_id, step_name, "failed", msg)
                break

            ctx = Context(run_id, step_name, self.store, self.llm, run["config"], use_cache=step.llm_cache)
            self.store.event(run_id, step_name, "started", f"visit={done_visits + 1}")
            try:
                result = step.handler(ctx) or StepResult.next()
            except Exception as e:
                # 산출물, 방문 횟수, 이동 모두 저장하지 않음. 다시 부르면 같은 단계부터 재개
                self.store.update_run(run_id, status="failed", error=f"{type(e).__name__}: {e}")
                self.store.event(run_id, step_name, "failed", traceback.format_exc(limit=5))
                break

            if self._commit(run_id, pipe, step, result, ctx.pending) in ("waiting_approval", "done"):
                break
        return self.store.get_run(run_id)

    def approve(self, run_id: str, comment: str | None = None, by: str | None = None, resume: bool = True) -> dict:
        run, appr, pipe = self._pending(run_id)
        with self.store.tx():
            self.store.decide_approval(appr["id"], "approved", comment, by)
            self.store.event(run_id, appr["step"], "approved", comment or "")
            self.store.update_run(run_id, status="running", current_step=pipe.after(appr["step"]))
        return self.run(run_id) if resume else self.store.get_run(run_id)

    def reject(self, run_id: str, comment: str, by: str | None = None, resume: bool = True) -> dict:
        run, appr, pipe = self._pending(run_id)
        step = pipe.step(appr["step"])
        back_to = step.on_reject or step.name
        with self.store.tx():
            self.store.decide_approval(appr["id"], "rejected", comment, by)
            self.store.put(run_id, f"feedback:{back_to}", comment, step=appr["step"])
            self.store.event(run_id, appr["step"], "rejected", f"→ {back_to}: {comment}")
            self.store.update_run(run_id, status="running", current_step=back_to)
        return self.run(run_id) if resume else self.store.get_run(run_id)

    def status(self, run_id: str) -> dict[str, Any]:
        run = self.store.get_run(run_id)
        run["pending_approval"] = self.store.pending_approval(run_id)
        run["artifacts"] = self.store.artifact_keys(run_id)
        return run

    # ------------------------------------------------------------------ internals

    def _pending(self, run_id: str) -> tuple[dict, dict, Pipeline]:
        run = self.store.get_run(run_id)
        appr = self.store.pending_approval(run_id)
        if appr is None:
            raise RuntimeError(f"{run_id}: 대기 중인 승인이 없습니다 (status={run['status']})")
        return run, appr, self.pipelines[run["pipeline"]]

    def _commit(self, run_id: str, pipe: Pipeline, step: Step, result: StepResult,
                pending: dict[str, Any] | None = None) -> str:
        artifacts = {**(pending or {}), **result.artifacts}
        own_feedback = f"feedback:{step.name}"
        with self.store.tx():
            for key, value in artifacts.items():
                self.store.put(run_id, key, value, step=step.name)
            # 이 단계가 성공했으므로 자기 앞으로 남은 반려 사유는 다 쓴 것으로 보고 지운다
            if own_feedback not in artifacts and self.store.get(run_id, own_feedback) is not None:
                self.store.put(run_id, own_feedback, None, step=step.name)
            self.store.bump_visit(run_id, step.name)
            if result.message:
                self.store.event(run_id, step.name, "log", result.message)

            if result.outcome == "wait" or (step.requires_approval and result.outcome == "next"):
                summary = result.approval_summary or result.message or f"{step.name} 결과 확인"
                aid = self.store.request_approval(run_id, step.name, summary, approver=step.approver)
                if result.auto_approve and result.outcome == "next":
                    # 자동 적용: 승인함에 기록이 남고(승인한 쪽 = auto_approve) 데이터 담당자가 되돌릴 수 있다
                    self.store.decide_approval(aid, "approved", "자동 적용", result.auto_approve)
                    self.store.event(run_id, step.name, "approved", f"자동 적용: {result.auto_approve}")
                else:
                    self.store.update_run(run_id, status="waiting_approval")
                    self.store.event(run_id, step.name, "waiting_approval", summary)
                    return "waiting_approval"

            if result.outcome == "done":
                self.store.update_run(run_id, status="done", current_step=None)
                self.store.event(run_id, step.name, "done", result.message)
                return "done"

            if result.outcome == "goto":
                if not result.goto or not pipe.has(result.goto):
                    raise ValueError(f"{step.name}: 잘못된 goto 대상 {result.goto!r}")
                nxt = result.goto
            else:
                nxt = pipe.after(step.name)
            self.store.event(run_id, step.name, "completed", f"→ {nxt}")
            self.store.update_run(run_id, current_step=nxt)
            return "running"
