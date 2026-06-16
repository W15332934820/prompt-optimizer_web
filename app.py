#!/usr/bin/env python3
"""
自动提示词优化系统 - Web 版本
Flask 主应用，提供 API 接口和任务管理
"""
import os
import json
import time
import uuid
import threading
import logging
from datetime import datetime
from flask import Flask, request, jsonify, send_file, render_template

from utils import read_test_cases, save_results, save_system_prompt
from generator import generate_responses
from evaluator import evaluate_responses
from optimizer import optimize_prompt

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
OUTPUT_DIR = os.path.join(BASE_DIR, "outputs")
os.makedirs(UPLOAD_DIR, exist_ok=True)
os.makedirs(OUTPUT_DIR, exist_ok=True)

tasks = {}


def run_optimization_task(task_id, config):
    """后台执行优化任务"""
    try:
        task = tasks[task_id]
        task.update({"status": "running", "progress": 0, "message": "正在初始化..."})

        # 提取配置
        excel_path = config["excel_path"]
        base_url = config["base_url"]
        api_key = config["api_key"]
        model = config["model"]
        max_iterations = config.get("max_iterations", 10)
        target_rate = config.get("target_rate", 0.98)
        criteria = config["criteria"]
        objective = config.get("objective", "")
        initial_prompt = config.get("initial_prompt", "")
        gen_batch_size = config.get("gen_batch_size", 5)
        eval_batch_size = config.get("eval_batch_size", 10)
        gen_temperature = config.get("gen_temperature", 0.7)
        gen_max_tokens = config.get("gen_max_tokens", 2048)

        # 读取测试集
        task["message"] = "正在读取测试集..."
        cases = read_test_cases(excel_path)
        total_cases = len(cases)
        task["message"] = f"已加载 {total_cases} 个测试用例"

        # 确定初始 prompt
        current_prompt = initial_prompt
        if not current_prompt and cases[0].get("system"):
            current_prompt = cases[0]["system"]

        # 迭代历史
        history = []
        best_prompt = ""
        best_pass_rate = 0.0
        best_iteration = 0

        for iteration in range(1, max_iterations + 1):
            task["current_iteration"] = iteration
            task["message"] = f"迭代 {iteration}/{max_iterations} - 生成模型回复..."

            # 生成回复
            def gen_progress(completed, total):
                task["progress"] = int(completed / total * 30)
                task["message"] = f"迭代 {iteration} - 生成回复: {completed}/{total}"

            generated_cases = generate_responses(
                cases, current_prompt, base_url, api_key, model,
                gen_temperature, gen_max_tokens, gen_batch_size, gen_progress
            )

            # 评估回复
            task["message"] = f"迭代 {iteration} - 评估模型回复..."

            def eval_progress(completed, total):
                task["progress"] = 30 + int(completed / total * 30)
                task["message"] = f"迭代 {iteration} - 评估回复: {completed}/{total}"

            evaluated_cases, pass_rate = evaluate_responses(
                generated_cases, criteria, base_url, api_key, model, eval_batch_size, eval_progress
            )

            # 统计
            passed = sum(1 for c in evaluated_cases if c.get("eval_pass", False))
            task["message"] = f"迭代 {iteration} - 通过率: {pass_rate:.1%} ({passed}/{total_cases})"

            # 保存本轮结果
            iter_output = os.path.join(OUTPUT_DIR, f"{task_id}_iter_{iteration:02d}.xlsx")
            save_results(excel_path, iter_output, evaluated_cases)

            # 更新最佳记录
            if pass_rate > best_pass_rate:
                best_prompt = current_prompt
                best_pass_rate = pass_rate
                best_iteration = iteration
                best_output = os.path.join(OUTPUT_DIR, f"{task_id}_best_prompt.txt")
                save_system_prompt(best_output, current_prompt, iteration, pass_rate)

            # 判断是否达标
            if pass_rate >= target_rate:
                history.append({
                    "iteration": iteration,
                    "pass_rate": pass_rate,
                    "changes_summary": "达标，停止优化",
                    "strategy": "-",
                    "confidence": "-",
                    "status": "SUCCESS",
                })
                task.update({
                    "status": "done",
                    "progress": 100,
                    "message": f"优化完成！通过率 {pass_rate:.1%} 达到目标 {target_rate:.1%}",
                    "best_iteration": iteration,
                    "best_pass_rate": best_pass_rate,
                    "best_prompt_file": f"{task_id}_best_prompt.txt",
                    "history": history,
                })
                return

            # 优化 prompt
            if iteration < max_iterations:
                task["progress"] = 65
                task["message"] = f"迭代 {iteration} - 优化 system prompt..."

                failed_cases = [c for c in evaluated_cases if not c.get("eval_pass", False)]
                history_log = "\n".join([f"迭代 {h['iteration']}: {h['pass_rate']:.1%} - {h['strategy']}" 
                                        for h in history[-5:]]) if history else ""

                opt_result = optimize_prompt(
                    current_prompt, failed_cases, evaluated_cases, pass_rate, iteration,
                    base_url, api_key, model, max_iterations, target_rate, criteria, objective, history_log
                )

                current_prompt = opt_result["optimized_prompt"]
                history.append({
                    "iteration": iteration,
                    "pass_rate": pass_rate,
                    "changes_summary": opt_result["changes_summary"],
                    "strategy": opt_result["strategy"],
                    "confidence": opt_result["confidence"],
                    "status": "OPTIMIZED",
                })

                # 保存每轮 prompt
                prompt_output = os.path.join(OUTPUT_DIR, f"{task_id}_prompt_iter_{iteration:02d}.txt")
                save_system_prompt(prompt_output, current_prompt, iteration, pass_rate)

                task["progress"] = 95
                task["message"] = f"迭代 {iteration} 完成，策略: {opt_result['strategy']}"
            else:
                history.append({
                    "iteration": iteration,
                    "pass_rate": pass_rate,
                    "changes_summary": "达到最大迭代次数",
                    "strategy": "-",
                    "confidence": "-",
                    "status": "MAX_ITER",
                })

        # 完成
        task.update({
            "status": "done",
            "progress": 100,
            "message": f"优化完成！最佳通过率: {best_pass_rate:.1%} (迭代 {best_iteration})",
            "best_iteration": best_iteration,
            "best_pass_rate": best_pass_rate,
            "best_prompt_file": f"{task_id}_best_prompt.txt",
            "history": history,
        })

    except Exception as e:
        logger.exception(f"任务 {task_id} 异常")
        tasks[task_id].update({"status": "error", "message": f"发生错误：{str(e)}"})


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/start", methods=["POST"])
def start_task():
    # 获取参数
    base_url = request.form.get("base_url", "").strip()
    api_key = request.form.get("api_key", "").strip()
    model = request.form.get("model", "").strip()
    max_iterations = int(request.form.get("max_iterations", 10))
    target_rate = float(request.form.get("target_rate", 0.98))
    criteria = request.form.get("criteria", "").strip()
    objective = request.form.get("objective", "").strip()
    initial_prompt = request.form.get("initial_prompt", "").strip()
    gen_batch_size = int(request.form.get("gen_batch_size", 5))
    eval_batch_size = int(request.form.get("eval_batch_size", 10))
    gen_temperature = float(request.form.get("gen_temperature", 0.7))
    gen_max_tokens = int(request.form.get("gen_max_tokens", 2048))
    input_file = request.files.get("input_file")

    # 参数校验
    if not base_url:
        return jsonify({"error": "请填写 API Base URL"}), 400
    if not api_key:
        return jsonify({"error": "请填写 API Key"}), 400
    if not model:
        return jsonify({"error": "请填写模型名称"}), 400
    if not criteria:
        return jsonify({"error": "请填写评估标准"}), 400
    if not input_file:
        return jsonify({"error": "请上传测试集文件"}), 400

    # 保存文件
    task_id = str(uuid.uuid4())
    excel_path = os.path.join(UPLOAD_DIR, f"{task_id}_input.xlsx")
    input_file.save(excel_path)

    # 创建任务
    config = {
        "excel_path": excel_path,
        "base_url": base_url,
        "api_key": api_key,
        "model": model,
        "max_iterations": max_iterations,
        "target_rate": target_rate,
        "criteria": criteria,
        "objective": objective,
        "initial_prompt": initial_prompt,
        "gen_batch_size": gen_batch_size,
        "eval_batch_size": eval_batch_size,
        "gen_temperature": gen_temperature,
        "gen_max_tokens": gen_max_tokens,
    }

    tasks[task_id] = {
        "status": "pending",
        "progress": 0,
        "message": "任务已创建...",
        "current_iteration": 0,
    }

    # 后台启动任务
    thread = threading.Thread(target=run_optimization_task, args=(task_id, config), daemon=True)
    thread.start()

    return jsonify({"task_id": task_id})


@app.route("/api/status/<task_id>")
def task_status(task_id):
    if task_id not in tasks:
        return jsonify({"error": "任务不存在"}), 404
    return jsonify(tasks[task_id])


@app.route("/api/download/<task_id>/<file_type>")
def download(task_id, file_type):
    if task_id not in tasks:
        return jsonify({"error": "任务不存在"}), 404

    task = tasks[task_id]
    if task["status"] != "done":
        return jsonify({"error": "任务尚未完成"}), 400

    if file_type == "best_prompt":
        filename = task.get("best_prompt_file")
        if not filename:
            return jsonify({"error": "最佳 prompt 文件不存在"}), 404
        filepath = os.path.join(OUTPUT_DIR, filename)
        return send_file(filepath, as_attachment=True, download_name="best_system_prompt.txt")

    elif file_type == "history":
        history = task.get("history", [])
        history_json = json.dumps(history, ensure_ascii=False, indent=2)
        return history_json, 200, {"Content-Type": "application/json; charset=utf-8"}

    return jsonify({"error": "未知文件类型"}), 400


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"\n✅ 自动提示词优化系统已启动")
    print(f"🌐 访问地址: http://localhost:{port}")
    print(f"📂 上传目录: {UPLOAD_DIR}")
    print(f"📂 输出目录: {OUTPUT_DIR}\n")
    app.run(debug=False, host="0.0.0.0", port=port)
