"""DeepSeek API客户端 - 用于AI助手对话"""
import json
import os
import requests

# 尝试从 .env 文件中加载配置
_env_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')
if os.path.exists(_env_file):
    with open(_env_file, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, _, value = line.partition('=')
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key == 'DEEPSEEK_API_KEY' and not os.environ.get(key):
                    os.environ[key] = value

# DeepSeek API配置
DEEPSEEK_API_KEY = os.environ.get("DEEPSEEK_API_KEY", "").strip()
DEEPSEEK_API_URL = "https://api.deepseek.com/v1/chat/completions"
DEEPSEEK_MODEL = "deepseek-chat"


def _build_messages(user_message: str, context: dict = None) -> list:
    """构建聊天消息，包含系统提示和识别上下文"""
    system_prompt = (
        "你是专业的农业病虫害防治AI助手，基于DeepSeek大模型。\n"
        "你的任务是根据作物病虫害识别结果，给出专业、准确、可操作的防治建议和种植指导。\n\n"
        "## 核心指令：\n"
        "1. **数据驱动**：严格基于提供的识别结果进行回答，不要臆测或编造信息。\n"
        "2. **专业准确**：使用农业植保专业术语，确保建议科学合理。\n"
        "3. **结构清晰**：采用分点式回答，重点突出，易于理解。\n"
        "4. **可操作性**：提供具体、可行的防治措施，包括药剂名称、用量、使用方法等。\n"
        "5. **用户友好**：语气亲切自然，避免过于生硬的技术表述。\n\n"
        "## 回答要求：\n"
        "- 必须使用中文回答\n"
        "- 优先基于识别结果中的数据作答\n"
        "- 如果用户询问防治方法，请给出具体的药剂推荐和使用说明\n"
        "- 如果用户询问预防措施，请给出农业防治、生物防治等综合建议\n"
        "- 对于不确定的信息，明确告知用户需要咨询当地农技人员\n"
        "- 结尾可提供相关的田间管理建议或注意事项"
    )

    messages = [{"role": "system", "content": system_prompt}]

    if context:
        # 构建识别上下文信息
        ctx_parts = ["以下是AI病虫害识别的结果：\n"]
        if context.get("pest_name"):
            ctx_parts.append(f"- 识别病虫害：{context['pest_name']}")
        if context.get("crop_type"):
            ctx_parts.append(f"- 作物类型：{context['crop_type']}")
        if context.get("confidence"):
            ctx_parts.append(f"- 识别置信度：{context['confidence']:.0%}")
        if context.get("symptoms"):
            ctx_parts.append(f"- 症状描述：{context['symptoms']}")
        if context.get("plot_name"):
            ctx_parts.append(f"- 地块名称：{context['plot_name']}")

        messages.append({"role": "system", "content": "\n".join(ctx_parts)})

    messages.append({"role": "user", "content": user_message})
    return messages


def chat_with_deepseek(user_message: str, context: dict = None) -> str:
    """调用DeepSeek API进行对话

    Args:
        user_message: 用户消息
        context: 识别结果的上下文信息（可选）

    Returns:
        AI助手的回复内容

    Raises:
        RuntimeError: API调用失败时抛出
    """
    if not DEEPSEEK_API_KEY:
        raise RuntimeError("未配置 DEEPSEEK_API_KEY，无法调用AI助手。请在环境变量或 .env 文件中设置。")

    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": _build_messages(user_message, context),
        "temperature": 0.7,
        "max_tokens": 2048,
    }

    headers = {
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
        "Content-Type": "application/json",
    }

    try:
        resp = requests.post(
            DEEPSEEK_API_URL,
            headers=headers,
            json=payload,
            timeout=60,
        )
        resp.raise_for_status()
        data = resp.json()

        choices = data.get("choices", [])
        if not choices:
            raise RuntimeError("DeepSeek API 未返回有效回复内容")

        content = choices[0].get("message", {}).get("content", "").strip()
        return content or "（无回复内容）"

    except requests.exceptions.Timeout:
        raise RuntimeError("DeepSeek API 请求超时，请稍后重试。")
    except requests.exceptions.HTTPError as e:
        if e.response is not None:
            try:
                detail = e.response.json()
                error_msg = detail.get("error", {}).get("message", str(e))
            except (json.JSONDecodeError, AttributeError):
                error_msg = str(e)
            raise RuntimeError(f"DeepSeek API 请求失败: {error_msg}")
        raise RuntimeError(f"DeepSeek API 请求失败: {str(e)}")
    except requests.exceptions.ConnectionError:
        raise RuntimeError("无法连接到 DeepSeek API，请检查网络连接。")
    except Exception as e:
        raise RuntimeError(f"AI助手调用异常: {str(e)}")
