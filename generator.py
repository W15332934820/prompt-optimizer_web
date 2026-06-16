"""
生成器模块：使用当前 system prompt 批量调用 LLM 生成模型回复（同步版本）
"""
import time
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
import httpx

logger = logging.getLogger("web_optimizer")


def _call_llm_sync(messages, base_url, api_key, model, temperature=0.7, max_tokens=2048):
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


def _generate_single(case, system_prompt, base_url, api_key, model, temperature, max_tokens):
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    for msg in case["history"]:
        messages.append({"role": msg["role"], "content": msg["content"]})
    if not messages or (len(messages) == 1 and messages[0]["role"] == "system"):
        messages.append({"role": "user", "content": "你好"})

    try:
        response = _call_llm_sync(messages, base_url, api_key, model, temperature, max_tokens)
        return response
    except Exception as e:
        logger.error(f"生成失败: {e}")
        return f"[ERROR] 生成失败: {e}"


def generate_responses(cases, system_prompt, base_url, api_key, model, temperature=0.7, 
                      max_tokens=2048, batch_size=5, progress_callback=None):
    total = len(cases)
    results = []
    completed = 0

    with ThreadPoolExecutor(max_workers=batch_size) as executor:
        futures = {}
        for i, case in enumerate(cases):
            f = executor.submit(_generate_single, case, system_prompt, base_url, api_key, 
                              model, temperature, max_tokens)
            futures[f] = i

        indexed_results = [None] * total
        for f in as_completed(futures):
            idx = futures[f]
            try:
                indexed_results[idx] = f.result()
            except Exception as e:
                indexed_results[idx] = f"[ERROR] 异常: {e}"
            completed += 1
            if progress_callback:
                progress_callback(completed, total)

    for i, case in enumerate(cases):
        updated = dict(case)
        updated["response"] = indexed_results[i]
        results.append(updated)

    return results
