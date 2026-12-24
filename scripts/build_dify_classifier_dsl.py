"""Generate native Dify 1.21.0 (DSL 0.7.0) Document Smart Classifier Workflow YAML."""

from __future__ import annotations

from pathlib import Path
import yaml

ROOT = Path(__file__).resolve().parents[1]
OUT_DSL_PATH = ROOT / "deploy" / "dify_nodes" / "hxl_doc_classifier_workflow.yml"
LLM_PROVIDER = "langgenius/deepseek/deepseek"
LLM_MODEL = "deepseek-flash"

CLASSIFIER_SYSTEM_PROMPT = """你是武汉华兴隆企业内部知识库管理员助手，负责根据上传文档的文件名、标题目录和正文摘录，准确判断文档类型与建议归属的知识库。

请严格从输入的候选文档类型（doc_types）中选择最匹配的一项，并且只输出一段合法 JSON（不要输出 Markdown 代码块、不要添加任何额外说明）：
{
  "doc_type": "<候选类型中的 id，例如 admin_policy / admin_notice / equipment_manual / fault_case / operation_sop / other_doc>",
  "suggested_tier": "<general_policy 或 aftersales_tech>",
  "summary": "<40字以内的简体中文一句话内容摘要>",
  "reason": "<50字以内的判断依据，说明命中了哪些内容特征>",
  "confidence": "<高 / 中 / 低>"
}

归属规则：
- 涉及公司考勤、请假、加班、奖惩、员工行为规范、全员行政通知、放假调休等全员公开内容 -> suggested_tier 为 general_policy；
- 涉及暖通/热泵/光伏/智慧能源设备参数、维修手册、故障报警排查、施工调试 SOP 等技术运维内容 -> suggested_tier 为 aftersales_tech；
- 无法确定时选 other_doc，confidence 填“低”，交由管理员人工定夺。"""


def build_classifier_dsl_dict() -> dict:
    """Assemble native Dify 0.7.0 Workflow DSL (Start -> LLM -> End)."""
    nodes = [
        {
            "id": "start",
            "type": "custom",
            "position": {"x": 80, "y": 240},
            "positionAbsolute": {"x": 80, "y": 240},
            "sourcePosition": "right",
            "targetPosition": "left",
            "width": 244,
            "height": 116,
            "selected": False,
            "zIndex": 0,
            "data": {
                "type": "start",
                "title": "文档输入",
                "selected": False,
                "variables": [
                    {
                        "variable": "filename",
                        "label": "文件名",
                        "type": "text-input",
                        "required": True,
                        "max_length": 200,
                        "options": [],
                    },
                    {
                        "variable": "excerpt",
                        "label": "标题与正文摘录",
                        "type": "paragraph",
                        "required": True,
                        "options": [],
                    },
                    {
                        "variable": "doc_types",
                        "label": "候选文档类型JSON",
                        "type": "paragraph",
                        "required": True,
                        "options": [],
                    },
                ],
            },
        },
        {
            "id": "llm_classify",
            "type": "custom",
            "position": {"x": 400, "y": 240},
            "positionAbsolute": {"x": 400, "y": 240},
            "sourcePosition": "right",
            "targetPosition": "left",
            "width": 244,
            "height": 98,
            "selected": False,
            "zIndex": 0,
            "data": {
                "type": "llm",
                "title": "文档类型智能判别",
                "selected": False,
                "model": {
                    "provider": LLM_PROVIDER,
                    "name": LLM_MODEL,
                    "mode": "chat",
                    "completion_params": {"temperature": 0.0, "thinking": False},
                },
                "prompt_template": [
                    {"role": "system", "text": CLASSIFIER_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "text": (
                            "【候选文档类型】\n{{#start.doc_types#}}\n\n"
                            "【文件名】\n{{#start.filename#}}\n\n"
                            "【文档内容摘录】\n{{#start.excerpt#}}"
                        ),
                    },
                ],
                "context": {"enabled": False, "variable_selector": []},
                "vision": {"enabled": False},
            },
        },
        {
            "id": "end",
            "type": "custom",
            "position": {"x": 720, "y": 240},
            "positionAbsolute": {"x": 720, "y": 240},
            "sourcePosition": "right",
            "targetPosition": "left",
            "width": 244,
            "height": 90,
            "selected": False,
            "zIndex": 0,
            "data": {
                "type": "end",
                "title": "返回分类JSON",
                "selected": False,
                "outputs": [
                    {
                        "variable": "result",
                        "value_selector": ["llm_classify", "text"],
                    }
                ],
            },
        },
    ]

    edge_pairs = [
        ("start", "start", "llm_classify", "llm"),
        ("llm_classify", "llm", "end", "end"),
    ]
    edges = [
        {
            "id": f"{src}-source-{dst}-target",
            "source": src,
            "sourceHandle": "source",
            "target": dst,
            "targetHandle": "target",
            "type": "custom",
            "zIndex": 0,
            "data": {
                "sourceType": src_type,
                "targetType": dst_type,
                "isInIteration": False,
                "isInLoop": False,
            },
        }
        for src, src_type, dst, dst_type in edge_pairs
    ]

    return {
        "app": {
            "description": "武汉华兴隆文档智能分类工作流：根据上传文档标题与正文摘录判定文档类型、目标知识库与理由。",
            "icon": "🗂️",
            "icon_background": "#EAF6F3",
            "icon_type": "emoji",
            "mode": "workflow",
            "name": "华兴隆文档智能分类工作流",
            "use_icon_as_answer_icon": False,
        },
        "dependencies": [],
        "kind": "app",
        "version": "0.7.0",
        "workflow": {
            "conversation_variables": [],
            "environment_variables": [],
            "features": {
                "file_upload": {},
                "opening_statement": "",
                "retriever_resource": {"enabled": False},
                "sensitive_word_avoidance": {"enabled": False},
                "speech_to_text": {"enabled": False},
                "suggested_questions": [],
                "suggested_questions_after_answer": {"enabled": False},
                "text_to_speech": {"enabled": False, "language": "", "voice": ""},
            },
            "graph": {
                "edges": edges,
                "nodes": nodes,
                "viewport": {"x": 0, "y": 40, "zoom": 0.8},
            },
        },
    }


def write_classifier_dsl() -> Path:
    dsl = build_classifier_dsl_dict()
    OUT_DSL_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_DSL_PATH.write_text(
        yaml.safe_dump(dsl, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    return OUT_DSL_PATH


if __name__ == "__main__":
    out = write_classifier_dsl()
    print(f"Generated Dify Classifier Workflow DSL -> {out}")
