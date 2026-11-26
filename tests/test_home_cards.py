

def test_voices_show_masked_values_as_gray_pill():
    """19부: 고객의 말의 가린 값([이름], [전화번호])은 회색 '가림' 꼬리표로 보인다(개인정보를 가린 것이 드러나게)."""
    from axagent.ui import home_cards as hc

    out = hc.voices([{"quote": "[이름] 사장님 말로는 인화지가 2주째 안 와요. [전화번호]로 연락 주세요", "who": "S-101",
                      "type": "키오스크와 사진관", "tag": "공급 지연"}])
    assert "[이름]" not in out and "[전화번호]" not in out
    assert "이름 가림" in out and "전화번호 가림" in out and "#E4E6EA" in out
