"""Generate a teacher-review safety checklist from indexed practice material."""

import json
import re

from openai import OpenAI

from agent_service import get_setting
from secure_database import get_practice
from safety_editor import normalize_pledge_statement, validate_items


SAFETY_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "올바른 안전 행동을 다짐하는 한 문장. 예: 착용합니다, 끕니다, 알립니다.",
                    },
                    "question_type": {
                        "type": "string",
                        "enum": ["yes_no"],
                    },
                    "options": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["예", "아니오"]},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                    "answer": {"type": "integer", "enum": [0]},
                    "explanation": {"type": "string"},
                    "origin": {
                        "type": "string",
                        "enum": ["source", "ai_suggested"],
                    },
                    "source": {"type": "string"},
                },
                "required": [
                    "question", "question_type", "options", "answer", "explanation",
                    "origin", "source",
                ],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}


# shortcut: catch obvious unsafe or non-action examples, teacher review covers context-dependent risks.
_REJECTED_ACTION = re.compile(
    r"젖은 손으로 (?:전기 부품|전선|플러그)(?:을|를) (?:만집니다|잡습니다|꽂습니다)\."
    r"|전원을 켠 채(?:로)? 배선을 (?:변경합니다|바꿉니다)\."
    r"|안전에 주의합니다\.|안전하게 작업합니다\.|완성도를 높입니다\."
)


def _validate_generated_checklist(checklist):
    if not isinstance(checklist, dict) or not isinstance(checklist.get("items"), list):
        raise ValueError("AI 안전 수칙의 응답 구조를 확인할 수 없습니다.")
    if not checklist["items"]:
        raise ValueError("자료에서 안전 점검 항목을 생성하지 못했습니다.")

    items = []
    for index, item in enumerate(checklist["items"], start=1):
        prefix = f"{index}번 안전 수칙"
        if not isinstance(item, dict) or any(
            not isinstance(item.get(field), str)
            for field in ("question", "question_type", "explanation", "origin", "source")
        ):
            raise ValueError(f"{prefix}의 문장·출처·해설 형식을 확인할 수 없습니다.")
        options = item.get("options")
        if not isinstance(options, list) or any(not isinstance(option, str) for option in options):
            raise ValueError(f"{prefix}의 O/X 선택지 형식을 확인할 수 없습니다.")
        if (
            item["question_type"] != "yes_no"
            or [option.strip() for option in options] != ["예", "아니오"]
            or type(item.get("answer")) is not int
            or item["answer"] != 0
        ):
            raise ValueError(f"{prefix}이(가) 신규 O/X 선택지와 O 정답 조건을 충족하지 않습니다.")
        question = normalize_pledge_statement(item["question"])
        if not question:
            raise ValueError(f"{prefix}을(를) 실천할 행동을 나타내는 평서문으로 작성해야 합니다.")
        if _REJECTED_ACTION.fullmatch(question):
            raise ValueError(f"{prefix}에 위험하거나 구체적인 예방 행동이 아닌 문장이 있습니다.")
        if item["origin"] not in {"source", "ai_suggested"}:
            raise ValueError(f"{prefix}의 출처 구분을 확인할 수 없습니다.")
        items.append({
            **item, "question": question, "options": [option.strip() for option in options],
            "explanation": item["explanation"].strip(), "source": item["source"].strip(),
        })

    errors = validate_items(items)
    if errors:
        raise ValueError(" ".join(errors))
    return {"items": items}


def generate_safety_checklist(practice_id):
    practice = get_practice(practice_id)
    if not practice:
        raise ValueError("등록된 실습을 찾을 수 없습니다.")
    vector_store_id = practice.get("vector_store_id")
    if not vector_store_id:
        raise ValueError("이 실습에는 RAG 자료가 연결되어 있지 않습니다.")
    api_key = get_setting("OPENAI_API_KEY")
    if not api_key:
        raise ValueError("OpenAI API 키가 설정되지 않았습니다.")

    prompt = f"""
너는 중학교 기술 교사의 실습 안전 점검 준비를 돕는 AI이다.

실습명: {practice['title']}
실습 설명: {practice['description']}

[작업]
연결된 실습 자료와 제작 단계를 검색하여 학생이 실습 시작 전에 핵심 안전 수칙을
짧게 상기하고 확인하는 선택형 안전 문항을 작성한다. 지식을 평가하는 시험이나
세부 규칙을 암기했는지 확인하는 문제가 아니다. 기본 3~5개를 권장하되
개수를 채우기 위해 불필요한 문항을 추가하지 않는다.

[문항 관점]
- 실습이 이미 끝났다고 가정하는 과거형 점검이 아니라 실습 전 또는 진행 중의 예방 활동이다.
- 작업 환경을 준비하는 행동, 앞으로 지킬 안전 행동, 위험 상황에 대응하는 행동 중
  이 실습에 필요한 수칙을 골라 작성한다.
- "했나요?", "사용했나요?", "확인했나요?"처럼 완료를 전제하는 표현을 기본형으로 쓰지 않는다.
  학생이 실천할 구체적인 행동을 '-ㅂ니다/-습니다'로 끝나는 평서문으로 작성한다.
  '착용합니다.', '전원을 끕니다.', '선생님께 알립니다.'처럼 자연스러운 종결을 사용한다.
  이 표현은 문체 예시이며 실제 수칙은 해당 실습 자료에 근거해 정한다.
- 과거형을 현재형으로 바꾸는 데 그치지 말고, 학생이 지금 확인하거나 앞으로 취할 수 있는 사고 예방 행동을 명시한다.
- 실습 종료 뒤의 상태를 확인하는 문항은 기본적으로 제외한다. 종료 시 반드시 필요한 안전 행동은 수행할 행동으로 제시한다.

[안전 체크리스트의 범위]
- 목적은 실습 직전 꼭 필요한 핵심 안전 수칙을 빠르게 떠올리고 확인하는 것이다.
- 도구 사용, 재료 취급, 작업 환경, 사고 예방, 위험 상황 대처에 직접 관련된 내용만 작성한다.
- 제작 정확도, 치수 측정의 정확성, 완성도, 조립 상태, 제작 성공 여부, 작업 진도는 제외한다.
- 측정 정확성, 부품 완성, 조립 결과처럼 제작 방법이나 품질을 확인하는 항목은 제외한다.
  단, 어떤 준비 행동이 미끄러짐이나 전도 같은 구체적인 부상을 막는 행동이라면
  제작 품질이 아니라 그 위험과 예방 행동만 질문한다.
- 치수나 제작 방법을 언급한 뒤 안전 행동을 덧붙이는 식으로 품질 점검과 안전 점검을
  한 질문에 섞지 않는다. 안전 행동만 남기고 치수ㆍ완성도ㆍ조립 방법은 제거한다.
- 실습 도중의 위험은 시작 전에 숙지할 예방 행동으로 표현한다.
- '안전하게 사용하기', '무리하지 않기', '주의하기' 같은 추상적인 표현만 쓰지 말고 학생이 무엇을 확인하거나 어떻게 행동할지 구체적으로 적는다.
- 아직 만들지 않은 결과물이나 부품을 이미 완성ㆍ고정ㆍ검사했는지 묻지 않는다.
- 재료의 취급 안전은 자료에서 확인되는 환기, 접촉 방지, 정리 등 실제 위험만 다룬다.
- 바닥과 작업대 정리, 보호구, 부상 시 작업 중지와 교사 알림 등 실습 전에
  확인하거나 숙지할 수 있는 행동 규칙으로 쓴다.
- 정리정돈, 청결, 보관은 실제 사고 예방과 직접 관련될 때만 포함하고, 제작 품질을 위한 항목은 제외한다.
- 유사하거나 중복되는 안전 수칙은 한 문항으로 통합한다.
- 한 질문에는 가급적 하나의 안전 점검 내용만 담는다.
- 올바른 안전 행동만 제시한다. X를 정답으로 만들기 위해 위험한 행동을 끼워 넣지 않는다.
- 출력 전에 각 질문을 다시 검사한다. 부상이나 사고 위험과 관계없이 제작 결과만으로
  판단할 수 있는 질문은 삭제하고, 둘 이상의 안전 행동을 묻는 질문은 나눈다.

[분석 기준]
- 자료에서 확인된 도구, 재료, 가공 방법과 제작 활동을 먼저 파악한다.
- 일반적인 안전 수칙보다 이 실습에서 실제로 발생할 가능성이 있는 주요 위험을 우선한다.
- 발생 가능성이나 피해가 낮은 세부 상황보다 반드시 기억해야 할 행동만 남긴다.
- 위험한 도구 사용이나 사고 가능성이 있는 작업에는 교사의 지도 또는
  확인이 필요하다는 점을 질문에 구체적으로 반영한다.
- 추상적이고 형식적인 일반 안전 문구는 최소화한다.
- 자료에서 확인되지 않은 도구, 재료, 작업 방법은 임의로 가정하지 않는다.
- 실습 자료나 실제 작업 특성에 근거가 없는 보호구 착용, 복장, 세부 안전 규정을
  임의로 의무화하지 않는다. 실제로 필요한 안전 수칙과 보호구는 빠뜨리지 않는다.
- 특정 실습이나 고정된 항목 수를 전제로 하지 않는다.
- 자료에서 확인되는 작업 형태와 환경을 구분한다.
  안전 위험이 적은 작업에는 자료에 없는 위험 요소나 보호 조치를 억지로 추가하지 않는다.
- 직접 관련된 위험을 찾기 어렵다면 개수를 채우기 위한 일반 문항을 만들지 않는다.

[항목 구분]
- source: 자료에 안전 수칙이 직접 명시된 경우에만 사용한다.
  source에는 슬라이드, 페이지, 문서 절 등 확인 가능한 근거를 작성한다.
- ai_suggested: 자료에서 확인된 도구·재료·작업 위험을 바탕으로 AI가
  추가 제안하는 경우 사용한다. source는 빈 문자열로 작성할 수 있다.
- teacher_added는 교사 편집용이므로 AI 출력에서는 사용하지 않는다.

[문항 형식]
- 저장 형식은 question_type "yes_no", options ["예", "아니오"], answer 0으로 통일한다.
- 학생 화면에서는 예를 O(올바른 행동), 아니오를 X(잘못된 행동)로 표시한다.
- explanation은 정답 또는 오답 뒤에 보여 줄 짧은 안전 설명이다.
- 질문, 선택지, 해설은 중학생 눈높이의 짧고 자연스러운 문장으로 쓴다.
- 학생이 복잡하게 생각하거나 긴 문장을 읽지 않고 바로 확인할 수 있게 한다.
- 위험한 행동을 구체적인 실행 절차처럼 따라 할 수 있게 설명하지 않는다.

[규칙]
1. 중학생이 약 1분 안에 답할 수 있는 짧고 구체적인 선택형 문항으로 작성한다.
2. 실습과 관련 없는 일반적인 안전 수칙은 추가하지 않는다.
3. 자료에 없는 수칙을 source로 표시하지 않는다.
4. AI 제안 항목은 반드시 교사의 검토가 필요한 제안임을 전제로 한다.
5. 체크리스트 완료가 실제 안전을 보장한다는 표현을 사용하지 않는다.
6. 제작 절차 자체가 아니라 준비 상태와 안전 행동을 묻는다.
7. 중학생이 바로 이해할 수 있는 짧고 구체적인 한 문장으로 쓴다.
8. 질문 번호를 문장에 포함하지 않는다.
9. JSON 이외의 문구를 출력하지 않는다.

[출력]
items: 선택형 안전 문항 목록
question: '-ㅂ니다/-습니다'로 끝나는 한 문장의 올바른 안전 행동
question_type: yes_no
options: ["예", "아니오"]
answer: 0
explanation: 짧은 안전 해설
origin: source 또는 ai_suggested
source: 자료 근거 또는 빈 문자열
"""
    response = OpenAI(api_key=api_key).responses.create(
        model="gpt-4.1-mini",
        input=prompt,
        tools=[{
            "type": "file_search",
            "vector_store_ids": [vector_store_id],
            "max_num_results": 10,
        }],
        tool_choice="required",
        include=["file_search_call.results"],
        text={
            "format": {
                "type": "json_schema",
                "name": "practice_safety_checklist",
                "strict": True,
                "schema": SAFETY_SCHEMA,
            }
        },
    )
    search_calls = [item for item in response.output if item.type == "file_search_call"]
    if not any(getattr(call, "results", None) for call in search_calls):
        raise ValueError("등록된 자료에서 검색 결과를 찾지 못했습니다.")
    if response.status != "completed":
        raise ValueError("AI 응답 생성이 완료되지 않았습니다.")
    try:
        checklist = json.loads(response.output_text)
    except json.JSONDecodeError as exc:
        raise ValueError("AI 안전 문항 형식을 확인할 수 없습니다.") from exc
    return _validate_generated_checklist(checklist)
