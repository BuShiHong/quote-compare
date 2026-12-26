---
title: 报价比价系统
emoji: 📦
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 8010
pinned: false
license: mit
short_description: 凯利德·跨境Q5 + 祺胜·易抵达 两个物流系统实时查价比价
---

# 报价比价系统（Hugging Face Space）

这是 [BuShiHong/quote-compare](https://github.com/BuShiHong/quote-compare) 的 Hugging Face Spaces 部署壳：

- `Dockerfile` 在构建时克隆 GitHub 仓库的 `main` 分支并安装依赖
- 运行账号通过 Space 的 **Settings → Variables and secrets** 配置（不会写进仓库）：
  - `KLD_USERNAME` / `KLD_PASSWORD`：凯利德·跨境Q5 账号
  - `ITDIDA_USERNAME` / `ITDIDA_PASSWORD`：祺胜·易抵达 账号
- 免费 CPU 套餐：48 小时无人访问会休眠，再次打开约 30 秒~1 分钟唤醒
- 更新代码：GitHub 推送后在本 Space 的 Settings 里点 **Factory rebuild**（或重新运行 `deploy/huggingface/deploy.py`）
