"""
优化器模块：根据评估结果和失败案例，使用 LLM 优化 system prompt（同步版本）
"""
import json
import re
import time
import logging
import httpx

logger = logging.getLogger("web_optimizer")

OPTIMIZER_SYSTEM_PROMPT = """你是一个专业的 Prompt 工程师，擅长优化 system prompt 以达到特定目标。

## 你的任务
根据当前 system prompt、评估结果和失败案例，生成一个优化后的 system prompt。

## 优化目标
{objective}

## 评估标准
{criteria}

## 当前迭代信息
- 当前迭代轮数: {iteration}/{max_iterations}
- 当前通过率: {pass_rate:.1%}
- 目标通过率: {target_rate:.1%}
- 失败案例数: {fail_count}/{total_count}

## 当前 System Prompt
```
{current_prompt}
```

## 失败案例分析
{failed_analysis}

## 历史优化记录
{history_log}

## 输出要求
请严格按照以下 JSON 格式输出（不要输出其他内容）：
{{
    "optimized_prompt": "优化后的完整 system prompt",
    "changes_summary": "简要说明做了哪些修改以及为什么（100字以内）",
    "confidence": "对这次优化能否提升通过率的信心评估（high/medium/low）",
    "strategy": "本次采用的优化策略"
}}

## 优化建议
1. 如果通过率较低（<50%），需要大幅调整策略，增加明确的约束条件
2. 如果通过率中等（50-80%），需要针对失败模式增加具体的边界情况处理
3. 如果通过率较高（>80%）但未达标，需要微调细节，处理边界 case
4. 保持 prompt 的清晰性和可执行性，避免过于冗长
5. 参考失败案例的具体模式，增加针对性的防护规则
6. 避免过度限制导致正常对话也受到影响
"""


def _call_llm_sync(messages, base_url, api_key, model, temperature=0.3, max_tokens=4096):
    url = f"{base_url.rstrip('/')}/chat/completions"
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    payload = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}

    for attempt in range(3):
        try:
            with httpx.Client(timeout=120.0) as client:
                resp = client.post(url, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
            return data["choices"][0]["message"]["content"]
        except Exception as e:
            if attempt < 2:
                time.sleep(2)
            else:
                raise e


def _extract_json(text):
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0))
            except:
                pass
    return {}


def _analyze_failed_cases(failed_cases, max_samples=20):
    if not failed_cases:
        return "无失败案例"
    samples = failed_cases[:max_samples]
    lines = []
    for i, case in enumerate(samples, 1):
        history = case.get("history", [])
        response = case.get("response", "")
        reason = case.get("eval_reason", "未知")
        last_user_msg = ""
        for msg in reversed(history):
            if msg["role"] == "user":
                last_user_msg = msg["content"][:200]
                break
        lines.append(f"### 失败案例 {i}")
        lines.append(f"- 用户输入: {last_user_msg}")
        lines.append(f"- 模型回复: {response[:200]}")
        lines.append(f"- 失败原因: {reason}")
        lines.append("")
    return "\n".join(lines)


def optimize_prompt(current_prompt, failed_cases, all_cases, pass_rate, iteration,
                   base_url, api_key, model, max_iterations, target_rate, criteria, 
                   objective, history_log=""):
    failed_analysis = _analyze_failed_cases(failed_cases)

    messages = [
        {"role": "system", "content": OPTIMIZER_SYSTEM_PROMPT.format(
            objective=objective,
            criteria=criteria,
            iteration=iteration,
            max_iterations=max_iterations,
            pass_rate=pass_rate,
            target_rate=target_rate,
            fail_count=len(failed_cases),
            total_count=len(all_cases),
            current_prompt=current_prompt if current_prompt else "（空，需要从零开始创建）",
            failed_analysis=failed_analysis,
            history_log=history_log if history_log else "（首次迭代，无历史记录）",
        )},
        {"role": "user", "content": "请根据以上信息，优化 system prompt 并以 JSON 格式输出。"},
    ]

    raw = _call_llm_sync(messages, base_url, api_key, model, temperature=0.3, max_tokens=4096)
    result = _extract_json(raw)

    optimized = {
        "optimized_prompt": str(result.get("optimized_prompt", current_prompt)),
        "changes_summary": str(result.get("changes_summary", "")),
        "confidence": str(result.get("confidence", "medium")),
        "strategy": str(result.get("strategy", "")),
    }

    return optimized
