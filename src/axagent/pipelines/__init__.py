"""파이프라인 등록부. 당일 과제에 맞춘 파이프라인을 여기에 추가한다."""

from axagent.pipelines import demo, plan, survey, update
from axagent.state import Pipeline


def registry() -> dict[str, Pipeline]:
    return {"demo": demo.build(), "survey": survey.build_pipeline(), "update": update.build_pipeline(),
            "plan": plan.build_pipeline()}
