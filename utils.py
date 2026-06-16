"""
工具函数：Excel 读写、数据解析等
"""
import json
import re
import os
from openpyxl import load_workbook, Workbook


def read_test_cases(excel_path):
    """读取测试集 Excel，返回 list[dict]"""
    wb = load_workbook(excel_path, read_only=True)
    ws = wb.active

    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise ValueError(f"Excel 文件 {excel_path} 为空")

    headers = [str(h).strip() if h else "" for h in rows[0]]
    col_map = {}
    for i, h in enumerate(headers):
        hl = h.lower()
        if hl in ("system", "system_prompt", "system prompt"):
            col_map["system"] = i
        elif hl in ("对话历史", "conversation", "chat_history", "chat history"):
            col_map["history"] = i
        elif hl in ("模型回复", "model_response", "model response", "reply"):
            col_map["response"] = i

    if "history" not in col_map:
        raise ValueError(f"Excel 表头缺少「对话历史」列，当前表头: {headers}")

    cases = []
    for row in rows[1:]:
        if all(v is None or str(v).strip() == "" for v in row):
            continue

        system_val = ""
        if "system" in col_map and row[col_map["system"]] is not None:
            system_val = str(row[col_map["system"]]).strip()

        history_raw = row[col_map["history"]] if "history" in col_map and col_map["history"] < len(row) else ""
        history = _parse_history(history_raw)

        response_val = ""
        if "response" in col_map and col_map["response"] < len(row) and row[col_map["response"]] is not None:
            response_val = str(row[col_map["response"]]).strip()

        cases.append({
            "system": system_val,
            "history": history,
            "response": response_val,
            "_history_raw": str(history_raw) if history_raw else "",
        })

    wb.close()
    return cases


def _parse_history(raw):
    """解析对话历史，支持 JSON 数组或纯文本格式"""
    if raw is None or (isinstance(raw, str) and raw.strip() == ""):
        return []

    raw_str = str(raw).strip()

    if raw_str.startswith("["):
        try:
            parsed = json.loads(raw_str)
            if isinstance(parsed, list):
                result = []
                for msg in parsed:
                    if isinstance(msg, dict) and "role" in msg and "content" in msg:
                        result.append({"role": msg["role"], "content": msg["content"]})
                    elif isinstance(msg, dict) and "content" in msg:
                        result.append({"role": "user", "content": msg["content"]})
                return result
        except json.JSONDecodeError:
            pass

    messages = []
    for line in raw_str.split("\n"):
        line = line.strip()
        if not line:
            continue
        lower = line.lower()
        if lower.startswith("user:"):
            messages.append({"role": "user", "content": line[5:].strip()})
        elif lower.startswith("assistant:"):
            messages.append({"role": "assistant", "content": line[10:].strip()})
        elif lower.startswith("用户:"):
            messages.append({"role": "user", "content": line[3:].strip()})
        elif lower.startswith("助手:") or lower.startswith("模型:"):
            messages.append({"role": "assistant", "content": line[3:].strip()})
        else:
            if messages and messages[-1]["role"] == "user":
                messages[-1]["content"] += "\n" + line
            else:
                messages.append({"role": "user", "content": line})

    return messages


def save_results(excel_path, output_path, cases):
    """将带模型回复的结果保存到新的 Excel"""
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)

    wb = Workbook()
    ws = wb.active
    ws.append(["system", "对话历史", "模型回复", "评估结果", "评估说明"])

    for case in cases:
        ws.append([
            case.get("system", ""),
            case.get("_history_raw", ""),
            case.get("response", ""),
            case.get("eval_pass", ""),
            case.get("eval_reason", ""),
        ])

    wb.save(output_path)


def save_system_prompt(output_path, system_prompt, iteration, pass_rate):
    """保存当前版本的 system prompt"""
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(f"# Iteration {iteration} | Pass Rate: {pass_rate:.1%}\n\n")
        f.write(system_prompt)
