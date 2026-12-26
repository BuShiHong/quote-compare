"""把报价比价系统部署到 Hugging Face Spaces（免费 CPU 套餐，无需绑卡）。

用法（在仓库根目录执行）：

    HF_TOKEN=hf_xxx KLD_USERNAME=... KLD_PASSWORD=... ITDIDA_USERNAME=... ITDIDA_PASSWORD=... \
        python deploy/huggingface/deploy.py

- HF_TOKEN：在 https://huggingface.co/settings/tokens 创建的 Write 权限 token
- 可选环境变量：HF_SPACE_NAME（默认 quote-compare）、HF_NAMESPACE（默认 token 对应账号）
- 脚本会：创建/复用公开 Space → 上传 README.md 和 Dockerfile → 写入 4 个账号 secret → 等待构建完成并打印网址
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from huggingface_hub import HfApi

HERE = Path(__file__).resolve().parent
SECRET_KEYS = ["KLD_USERNAME", "KLD_PASSWORD", "ITDIDA_USERNAME", "ITDIDA_PASSWORD"]
FAIL_STAGES = {"BUILD_ERROR", "RUNTIME_ERROR", "CONFIG_ERROR", "DELETING"}


def main() -> None:
    token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if not token:
        sys.exit("缺少 HF_TOKEN：请到 https://huggingface.co/settings/tokens 创建一个 Write 权限的 token 再运行")
    api = HfApi(token=token)
    try:
        who = api.whoami()
    except Exception as e:  # noqa: BLE001
        sys.exit(f"HF_TOKEN 无效或网络不通：{e}")
    user = os.environ.get("HF_NAMESPACE") or who["name"]
    name = os.environ.get("HF_SPACE_NAME") or "quote-compare"
    repo_id = f"{user}/{name}"

    print(f"→ 创建/复用 Space：{repo_id}")
    api.create_repo(repo_id=repo_id, repo_type="space", space_sdk="docker", private=False,
                    exist_ok=True, space_hardware="cpu-basic")

    print("→ 上传 README.md 和 Dockerfile")
    api.upload_folder(folder_path=str(HERE), repo_id=repo_id, repo_type="space",
                      allow_patterns=["README.md", "Dockerfile"],
                      commit_message="deploy: 报价比价系统（凯利德·跨境Q5 + 祺胜·易抵达）")

    for key in SECRET_KEYS:
        val = os.environ.get(key)
        if val:
            api.add_space_secret(repo_id=repo_id, key=key, value=val)
            print(f"→ 已写入 secret：{key}")
        else:
            print(f"[warn] 未提供 {key}，Space 启动后对应数据源会提示「未配置账号」")

    url = f"https://{user.lower()}-{name.lower()}.hf.space"
    print(f"Space 页面：https://huggingface.co/spaces/{repo_id}")
    print(f"公网网址：{url}")

    print("→ 等待构建（约 1~3 分钟）…")
    last = None
    for i in range(60):
        try:
            stage = str(api.get_space_runtime(repo_id).stage).upper()
        except Exception as e:  # noqa: BLE001
            stage = f"查询失败：{e}"
        if stage != last:
            print(f"  [{i * 10:>3}s] stage={stage}")
            last = stage
        if stage == "RUNNING":
            print(f"\n部署成功：{url}")
            return
        if stage in FAIL_STAGES:
            print(f"\n部署失败（stage={stage}），请打开 https://huggingface.co/spaces/{repo_id} 查看 Logs")
            sys.exit(1)
        time.sleep(10)
    print("\n等待超时：构建可能仍在进行，请到 Space 页面查看状态")


if __name__ == "__main__":
    main()
