# 报价比价系统

仿照「跨境Q5（kld.intelink.net.cn）」报价查询做的多物流系统查价比价工具：Python 后端（FastAPI）+ 原生网页前端，同时实时查询多个物流系统的报价，合并到一张表里按产品类目筛选、按总价/综合评分排序，并自动标出最优报价。

当前已接入以下**实时**数据源，没有离线样本：

| id | 名称 | 类型 | 平台 / 接口 | 环境变量前缀 |
|---|---|---|---|---|
| `kld` | 凯利德·跨境Q5 | `kld` | 跨境Q5：https://kld.intelink.net.cn | `KLD_` |
| `itdida` | 祺胜·易抵达 | `itdida` | 易抵达：https://qsh.itdida.com/itdida-api（websocket 推送结果） | `ITDIDA_` |
| `guanyu` | 冠誉 | `itdida` | 易抵达：https://gyqq.itdida.com/itdida-api | `GUANYU_` |
| `lkl` | 乐凯龙 | `itdida` | 易抵达：https://lkl.itdida.com/itdida-api | `LKL_` |
| `dtd` | 鼎泰达 | `kld` | 跨境Q5：https://dtdcn.intelink.net.cn（companyId 10447） | `DTD_` |
| `hangyu` | 航宇 | `kuajingv5` | 跨境V5：http://120.78.213.250:21000 | `HANGYU_` |
| `yht` | 永恒泰 | `kuajingv5` | 跨境V5：http://47.115.225.86:21000 | `YHT_` |
| `junhui` | 均辉 | `junhui` | 均辉速递：https://www.hecny.cc（表单登录 + HTML 表格查价） | `JUNHUI_` |
| `chaorun` | 超润 | `chaorun` | K5 客服系统：https://chaorun.kingtrans.cn（表单登录 + HTML 表格查价） | `CHAORUN_` |
| `yidai` | 一代 | `yidai` | 一代 OMS：https://erp.1st56.com（JWT 登录 + 两步查价） | `YIDAI_` |

> 冠誉、乐凯龙与祺胜·易抵达是同一套「易抵达跨境物流系统」（只是公司子域名不同），鼎泰达与凯利德是同一套「跨境Q5」平台（公司编号不同），所以直接复用现有适配器，按各自 `base_url` / `company` 区分，不需要新代码。
> 每个系统的账号密码取环境变量 `<前缀>USERNAME` / `<前缀>PASSWORD`（如 `GUANYU_USERNAME` / `GUANYU_PASSWORD`），或写在本地文件 `config/systems.local.json`（已被 `.gitignore` 忽略，不会提交到公开仓库）。

## 功能一览

- **产品页签**：全部产品 / DHL / FEDEX / UPS / 专线（来自 kld 元数据；易抵达按承运商/渠道名归类到同样的四个页签）
- **查询条件**：转运仓、目的地（232 个国家，A-Z 索引 + 搜索）/ FBA 仓库（714 个，可搜索）、包装类型（WPX/DOC/PAK）、货物类型、件数、实重(KG)、体积(CBM)、更多条件（邮编/城市/州省/地址）
- **结果区**：查询条件摘要、各系统统计（有效/渠道数 + 异常原因分布）、产品类目筛选、系统筛选、关键词即时筛选（代理 / 产品 / 类目 / 备注）、排序（总价最低 / 综合评分 / 单价最低）
- **最优标记**：`总价最低`（金色）、`综合最优`（绿色）、`单价最低`（蓝色）——在所有已勾选系统的有效报价里统一比较
- **明细弹窗**：运费（含/不含燃油）、燃油率、燃油费、附加费明细（名称/金额/公式/说明）、运费公式、计费重、材积除数、综合评分拆解
- **备注弹窗**：显示该渠道的完整备注文本（易抵达的备注是长文本，已把 `</br>` 转成换行）
- **查询历史**：保存在浏览器 localStorage，点击可恢复条件重新查询，最多 10 条
- **多数据源对比**：勾选多个系统同时查价，同一张表里对比（每行标注代理）；某个系统失败不影响其他系统出结果

## 综合评分规则

```
综合评分 = 价格分 × 0.8 + 费用透明度分 × 0.1 + 时效分 × 0.1
- 价格分：100 × 本次最低总价 ÷ 该条总价（总价最低者 = 100）
- 费用透明度分：附加费为 0 或带有附加费明细 = 100，否则 60
- 时效分：有时效数据时 100 × 最短时效 ÷ 该条时效；未设置时效 = 60
```

> 时效分只在映射里提供了 `aging`（数字天数）时参与计算。kld 接口没有时效字段；易抵达接口返回的 `costTime` 是「该渠道本次查询耗时（毫秒）」，不是运输时效，所以两家目前都没有时效数据，时效分均为 60（按「未知」计）。页面上时效列显示「未设置时效」。

## 运行方法

环境：Python 3.10+（本机 3.14），依赖：fastapi、uvicorn、requests、pydantic、websocket-client（本机已安装）。

```bash
cd D:/杂任务/报价比价系统

# 方式一：环境变量（每个系统一对 <前缀>USERNAME / <前缀>PASSWORD，前缀见上表：KLD_ ITDIDA_ GUANYU_ LKL_ DTD_）
# Windows PowerShell：$env:KLD_USERNAME="你的账号"; $env:KLD_PASSWORD="你的密码"; ...
KLD_USERNAME=... KLD_PASSWORD=... ITDIDA_USERNAME=... ITDIDA_PASSWORD=... python -m uvicorn app:app --host 127.0.0.1 --port 8010

# 方式二（推荐本机使用）：把账号密码写进 config/systems.local.json（不会提交到 GitHub），直接启动
python -m uvicorn app:app --host 127.0.0.1 --port 8010
```

`config/systems.local.json` 的格式（按 `id` 覆盖 `config/systems.json` 里对应系统的 `username` / `password`，没列出的系统用环境变量或留空）：

```json
{
  "systems": [
    {"id": "guanyu", "username": "账号", "password": "密码"},
    {"id": "dtd", "username": "账号", "password": "密码"}
  ]
}
```

然后浏览器打开 <http://127.0.0.1:8010/>。

- 不设置某家的环境变量也可以启动：那一家在查价时会报「未配置 … 账号」，其他系统不受影响。
- 也可以直接在 `config/systems.json` 的对应项里填 `username` / `password`（明文，且这个文件是公开仓库的一部分，**不要把真实账号密码写进去**）。
- 易抵达是 websocket 推送结果的异步查价，一次查价约 5 秒（97 个渠道全部返回后才结束）；短时间连续查询可能被对方限流（HTTP 500「请求过于频繁」），适配器会自动等待后重试（最多 3 次）。
- 鼎泰达的 `destId` / `withStatId` 与凯利德不同：适配器会按 `destCode`（如 `US`）和仓库名/编码在鼎泰达自己的元数据里重新映射（美国 → 199614；鼎泰达没有「福永仓」，仓库用鼎泰达自己的默认值），不会把凯利德的编号直接发过去。

运行测试：

```bash
# 纯离线（合成数据 + mock）：实时用例会自动跳过
python -m pytest tests -q

# 带上实时用例（kld 需要 KLD_USERNAME/KLD_PASSWORD；易抵达需要 ITDIDA_USERNAME/ITDIDA_PASSWORD；
# 双系统融合需要四个都有；冠誉需要 GUANYU_USERNAME/GUANYU_PASSWORD；鼎泰达需要 DTD_USERNAME/DTD_PASSWORD）
KLD_USERNAME=... KLD_PASSWORD=... ITDIDA_USERNAME=... ITDIDA_PASSWORD=... python -m pytest tests -q
```

## 部署到 Hugging Face Spaces（免费 CPU 套餐，无需绑卡，推荐）

`deploy/huggingface/` 里是该平台的部署壳：`Dockerfile` 在构建时克隆本仓库 `main` 分支并启动服务（监听 8010 端口，`README.md` 里的 `app_port: 8010` 已声明）；`deploy.py` 用 Hugging Face 的 API 一步完成创建 Space、上传文件、写入账号 secret。

1. 注册/登录 <https://huggingface.co>（只要邮箱，不用绑卡）。
2. 打开 <https://huggingface.co/settings/tokens> → **Create new token** → 类型选 **Write** → 复制 `hf_...` 开头的 token。
3. 在仓库根目录运行（token 和账号都走环境变量，不会写进仓库）：

   ```bash
   HF_TOKEN=hf_xxx KLD_USERNAME=... KLD_PASSWORD=... ITDIDA_USERNAME=... ITDIDA_PASSWORD=... \
     python deploy/huggingface/deploy.py
   ```

   脚本会：创建公开 Space `https://huggingface.co/spaces/<用户名>/quote-compare` → 上传 `README.md` 和 `Dockerfile` → 写入 `KLD_USERNAME` / `KLD_PASSWORD` / `ITDIDA_USERNAME` / `ITDIDA_PASSWORD` 四个 secret → 等构建完成并打印公网网址 `https://<用户名>-quote-compare.hf.space`。

也可以手动操作：在 <https://huggingface.co/new-space> 新建 Space（SDK 选 **Docker**、模板 Blank、硬件 **CPU basic · Free**），再把 `deploy/huggingface/README.md` 和 `Dockerfile` 两个文件传上去，并在 Space 的 **Settings → Variables and secrets** 里添加 4 个 secret（`KLD_USERNAME`、`KLD_PASSWORD`、`ITDIDA_USERNAME`、`ITDIDA_PASSWORD`）。

注意：

- **账号是共享的**：公网网址上的每一次查价都用你在 Space 里配置的两个系统账号实时请求对方接口。网址发给谁，谁就能用你的账号查价。
- **免费套餐会休眠**：48 小时没人访问后 Space 会休眠，再次打开约 30 秒~1 分钟唤醒；查价本身约 4~8 秒。
- **更新代码**：GitHub 推送新代码后，在 Space 的 Settings 里点 **Factory rebuild**，或重新运行一次 `deploy.py`。
- 国内访问 `hf.space` 可能需要梯子；对方的物流系统如果对境外机房 IP 有限制，Space 的 Logs 里会看到对应报错。
- 不想公开时，在 Space 的 Settings 里把可见性改为 Private 或删除 Space。

## 部署到 Render（免费套餐需要绑卡验证）

仓库自带 `render.yaml`（Render Blueprint）和 `Dockerfile`，不需要改代码：

1. 用 GitHub 账号登录 <https://render.com>（免费，无需信用卡）。
2. 点下面的按钮（或在 Render 控制台选 **New → Blueprint**，选择 `quote-compare` 仓库）：

   [![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/BuShiHong/quote-compare)

3. Render 会按 `render.yaml` 创建免费 Web 服务（新加坡区域），并让你填写 4 个环境变量（`sync: false`，不会存进仓库）：
   - `KLD_USERNAME` / `KLD_PASSWORD`：凯利德·跨境Q5 账号
   - `ITDIDA_USERNAME` / `ITDIDA_PASSWORD`：祺胜·易抵达 账号
4. 点 **Apply / Deploy**，等 1~2 分钟构建完成，Render 会给一个 `https://quote-compare-xxxx.onrender.com` 的公网网址，任何人打开就能查价比价。

注意：

- **账号是共享的**：公网网址上的每一次查价都用你在 Render 里配置的两个系统账号实时请求对方接口。网址发给谁，谁就能用你的账号查价（对方系统可能看到同一账号的查询频率）。
- **免费套餐会休眠**：15 分钟没人访问后服务会休眠，下次打开要等约 1 分钟冷启动；查价本身约 4~8 秒。
- 对方的物流系统可能对境外机房 IP 有限制；如果部署后某一栏报登录/网络错误，看 Render 的 Logs 排查。
- 不想公开网址时，Render 控制台里可以暂停或删除服务；想换账号直接改环境变量后重新部署即可。

用 Docker 自己部署到任意服务器：

```bash
docker build -t quote-compare .
docker run -d -p 8010:8010 \
  -e KLD_USERNAME=... -e KLD_PASSWORD=... \
  -e ITDIDA_USERNAME=... -e ITDIDA_PASSWORD=... \
  quote-compare
```

## 用 GitHub Codespaces 临时公网访问（免费，无需绑卡）

不想绑卡时，可以直接用 GitHub 自带的 Codespaces 跑起来，拿到一个 `https://<codespace 名>-8010.app.github.dev/` 的公网网址（仓库里的 `.devcontainer/devcontainer.json` 已配好自动安装依赖、启动服务、公开 8010 端口）：

1. **配置 Codespaces secrets**（仓库 Settings → Secrets and variables → Codespaces → New repository secret，或 <https://github.com/settings/codespaces> 新建并授权给 `quote-compare` 仓库）：
   - `KLD_USERNAME`、`KLD_PASSWORD`：凯利德·跨境Q5 账号
   - `ITDIDA_USERNAME`、`ITDIDA_PASSWORD`：祺胜·易抵达 账号
2. 打开仓库首页 → **Code → Codespaces → Create codespace on main**。
3. 等 1 分钟左右环境初始化完成：会自动 `pip install` 并后台启动服务，同时自动打开 8010 端口的预览页。
4. 在 Codespace 下方的 **Ports（端口）** 面板里，8010 端口那一行右键 → **Port Visibility → Public**（devcontainer 已默认设为 public，若仍显示 Private 就手动点一下），然后复制它的 Forwarded Address（形如 `https://xxx-8010.app.github.dev/`）发给别人即可访问。
5. 没配 secrets 时服务也能启动，但两个系统会报「未配置账号」；也可以直接在 Codespace 终端里临时 `export KLD_USERNAME=... KLD_PASSWORD=... ITDIDA_USERNAME=... ITDIDA_PASSWORD=...` 后执行 `bash scripts/start_codespace.sh`。

注意：

- **临时性质**：Codespace 默认闲置 30 分钟自动停止，停止后网址就打不开；回到 <https://github.com/codespaces> 重新打开同一个 Codespace（网址不变），启动脚本会再次拉起服务。
- **免费额度**：GitHub 个人免费账号每月 120 核时 + 15GB 存储（2 核机器约 60 小时/月）。不用时在 Codespaces 页面点 Stop / Delete，避免耗额度。
- **账号是共享的**：拿到网址的人都在用你配置的两个系统账号查价。
- 服务日志：Codespace 终端里 `tail -f /tmp/quote-compare.log`。

## 数据来源说明

### 1. 凯利德·跨境Q5（实时，type = kld）

`adapters/kld.py` 用纯 Python 实现了原站的全部鉴权与查价接口（算法从前端 JS 还原）：

- 登录：`POST /usr/user/login/passwd`（`passwd` = base64(密码)）→ `data.token`
- 会员登录：`POST /mms/member/login` → 取 `membershipId`、`salesUserId`、`saleStatId`
- 请求头：`token`（base64 JSON 再字符替换）、`sign`（排序拼接 → base64 → 拼密钥 → MD5 大写）、`version`、`locale`
- 查价：`POST /prd/quote/v2/product`，美国 1 件 10KG 0.1CBM 返回 303 条渠道，其中 `exception` 为空的 58 条为有效报价
- 元数据：产品大类 `/prd/productLarge/guest/limit`、目的地/FBA `/prd/productLarge/guest/0/noisolate/details`、仓库 `/org/stat/calltable`
- 元数据会缓存到 `data/meta/kld_meta.json`（12 小时有效，接口失败时回退到本地缓存）

### 2. 祺胜·易抵达（实时，type = itdida）

`adapters/itdida.py` 从前端 JS 和抓包还原了整套流程（`https://qsh.itdida.com/itdida-flash/desktop/price-query`）：

1. **登录**：`POST {base}/login`（表单 `username` / `password`）→ 响应头 `authorization` 即 JWT，后续请求带 `Authorization: Bearer <token>`（6 小时内复用，过期/403 时自动重登）
2. **客户端令牌**：每个请求带请求头 `w` = 客户端随机 32 位 hex，同时是 websocket 路径令牌
3. **websocket**：`GET {base}/flash/websocket/url` 取 wss 地址，拼上 `/<w>` 连接，连上后发 `{"channel":"heartbeat","data":"<w>"}` 保活
4. **创建会话**：`POST {base}/flash/price/query/session`（表单 `sessionId` = 随机 32 位 hex）→ `data` 即 `cancelToken`
5. **发起查价**：`POST {base}/flash/price/query`（JSON，含 `websocketSessionId` / `websocketToken` / `cancelToken`），响应本身 `data` 为空，结果经 websocket 推送：
   - `channel=queryPriceBefore`：`data.priceModels` 为本次要查的渠道清单（id / channelName / code）
   - `channel=queryPriceSingleResult`：每个渠道一条报价，`data.id` 对应渠道 id；`success=false` 时 `errorMsg` 是原因（如「国家和地区[US]无服务」「运费为0」）；收到条数 == 清单条数即完成
6. **防篡改摘要头**（缺了会 403「无权访问」）：
   - `i` = visitor（32 位 hex）
   - `d = md5( md5(body)[2:] + f + md5(body)[2:] + f[3:] + path )`，其中 `f = md5("/" + subdomain + "|" + visitor)`，`path = /itdida-api/flash/price/query`，`body` 是发出去的 JSON 原串（无空格）
7. **请求参数**：目的地通过 `POST {base}/flash/autocomplete/countryFuzzy`（`{"query":"US"}` 或 `{"query":"美国"}`）查出国家模型；包裹类型 DOC=0 / WPX=1 / PAK=2；物流方式 `wayTypeList` 默认 `[0, 2]`（快递 + 专线）；`weight` 是**单件重量**，`pieceCount` 是件数，`unitModelList` 是单件尺寸（cm）
8. **字段映射**：`channelName→productName`、`priceNo→productCode`、`carrier→productCategoryName`、`chargeableWeight→weig`、`volumeDivisor→divSize`、`freightConversion→chargeYf`、`freightValue→chargeYfNoFuel`、`freightFuelCostsValue→fuelCharge`、`freightFuelCostsRate→fuelRate`、`totalSurchargeConversion→otherfeeStandard`、`summaryConversion→totalChargeStandard`、`summaryConversionUnitPrice→totalChargeUnitSum`、`area→zoneSchemeZoneName`、`tags→quoteGroupName`、`freightCurrency→standardCur`、`description→remarkList`；`fees` 里除「运费」以外的费用项 → `otherfeeList`
9. **页签归类**：`carrier`/渠道名含 DHL → DHL；FEDEX / HKFED / 联邦 → FEDEX；UPS → UPS；其余（海运、OCS、专线等）→ 专线。与 kld 的页签 ID 对齐（1559/1560/1561/1469）
10. 实测（美国，1 件 10KG 0.1CBM，WPX）：97 个渠道，约 30 条有效报价，最低「美国联邦-6日达」总价 913.4 元（单价 91.34）

**已知近似**：易抵达按「单件长宽高」计抛，而本系统的查询条件只有总体积（CBM）。适配器把每件体积折算成正方体边长（`边长 = (体积cm³ ÷ 件数)^(1/3)`，保留 2 位小数）填进 `unitModelList`，单件重量 = 实重 ÷ 件数。所以计费重/总价与在易抵达页面手填「100×100×10」这类长条尺寸会略有差异；按正方体算的计费重通常不小于真实尺寸，属于偏保守的估算。

### 3. 冠誉 / 乐凯龙 / 鼎泰达（复用现有适配器）

这三家分别是前面两个平台的其它公司租户，登录、查价协议完全相同，只是配置不同：

| 系统 | 类型 | 关键配置 | 实测（美国 1 件 10KG 0.1CBM） |
|---|---|---|---|
| 冠誉 | `itdida` | `base_url=https://gyqq.itdida.com/itdida-api`，`subdomain=gyqq`，Origin/Referer 按 base_url 自动推导 | 94 个渠道 / 17 条有效，最低「GF006-韩国联邦IE5000全区价」1267.63 |
| 乐凯龙 | `itdida` | `base_url=https://lkl.itdida.com/itdida-api`，`subdomain=lkl` | 99 个渠道 / 32 条有效，最低 1217.37 |
| 鼎泰达 | `kld` | `base_url=https://dtdcn.intelink.net.cn`，`company=10447`，`company_id=10447`，`system_code=MMS.WEB.C` | 102 个渠道 / 11 条有效，最低「香港UPS蓝单6000小货」1125.45 |

- 易抵达平台的多公司支持：`adapters/itdida.py` 的 `origin`/`referer` 由 `base_url` 推导，摘要头 `d` 里的 `subdomain` 取配置（或域名第一段），账号密码按系统 id 取 `<ID>_USERNAME`/`<ID>_PASSWORD`。
- 跨境Q5 平台的多公司支持：`adapters/kld.py` 的元数据缓存按系统 id 分文件（`data/meta/kld_meta.json`、`data/meta/dtd_meta.json`…），账号密码同样按系统 id 取环境变量；查价时把请求里的 `destCode`/`statCode`/`statName` 映射成该公司自己的 `destId`/`withStatId`（鼎泰达的元数据里仓库只有「总部」「打单客户」，没有「福永仓」，此时不传别家公司的 `withStatId`）。
- 鼎泰达的 `/org/stat/calltable`（仓库列表）在登录后仍可能返回校验错误，此时仓库列表回退为配置里的 `warehouses`（不填则为空），不影响查价。

### 4. 航宇 / 永恒泰（跨境V5 平台，type = kuajingv5）

`adapters/kuajingv5.py` 是从浏览器抓包还原的「跨境V5（TMS-SaaS）」平台适配器，航宇和永恒泰是同一平台的不同公司，只是 `base_url` 不同：

1. **登录**：`POST {base}/tms-saas-all/user/oms/login`（表单 `userNo` / `password` / `companyNo` / `domain`）→ `body.token`（UUID）
   - `password` = base64(密码) 再按 `a→- c→# x→^ M→$` 替换（如 `123456` → `$TIzNDU2`）
2. **请求头**：
   - `token` = base64(JSON `{timestamp, nonce, token}`) 再做同样的字符替换（登录时 `token` 为 `null`）
   - `sign` = `MD5( base64( 按 key 排序的 "k=v&k=v" ) + 密钥 ).upper()`，参与签名的是 `{timestamp, nonce, version:"1.0", token}` + 表单字段（空值不参与）——**与凯利德·跨境Q5 是同一套算法和密钥**（已用抓包的登录/查价请求逐一复现验证）
   - 其它头：`locale: zhCN`、`version: 1.0`、`Content-Type: application/x-www-form-urlencoded;charset=UTF-8`
3. **查价**：`POST {base}/tms-saas-all/oms/bms/quoteObj/list`（表单）
   字段：`destNo`=国家代码（如 US）、`weig`=收费重(KG)、`packing`=包装类型（WPX/DOC/PAK）、`reZip`=邮编、`goodsType`/`hubType`/`categoryType`/`businessType`=筛选（留空=全部）、`includeNotUsing=0`、`statTime`/`statTimeItem`=查询时间
4. **字段映射**：`name→productName`、`code→productCode`、`categoryType/hubType→productLargeName`（UPS/DHL/FEDEX/专线 页签）、`hubType→productCategoryName`、`weig→weig`、`divSize→divSize`、`standardCharge→chargeYf`、`fuelRate→fuelRate`、`otherStandardFeeSum→otherfeeStandard`、`standardFeeSum→totalChargeStandard`（总费用）、`otherFeeUnitSum→totalChargeUnitSum`（单价）、`formulaView→formulaYf`、`quoteName→quoteGroupName`、`otherFeeList[]→otherfeeList`（`ardedName`/`feestandard`/`formula`/`descFormula`）
5. **收费重近似**：跨境V5 的查价接口只接收一个 `weig`（收费重），没有长宽高/件数参数。适配器按 `收费重 = max(实重, 体积CBM×1e6÷6000)` 计算（除数可用配置 `vol_divisor` 改），与各家渠道自己的材积除数（响应里的 `divSize`，5000/5500/6000 等）会有差异，属于近似估算。
6. 实测（美国，1 件 10KG 0.1CBM，WPX，收费重 16.67）：航宇 21 条渠道全部有效，最低「UPS进口到香港红单特惠价（5000）」841.0 元；永恒泰 62 条渠道全部有效，最低「CNU-19大陆UPS蓝5500…」1235.21 元。

### 5. 均辉（type = junhui）

`adapters/junhui.py` 是从浏览器抓包还原的均辉速递（JSP 老站）适配器：

1. **登录**：`POST {base}/operlogin`（表单 `name`=用户代码、`pwd`=密码）→ 返回后台框架页（含 `/welcome.htm` iframe）；会话靠 JSESSIONID cookie；失败时返回的仍是登录页（含 `loginForm` / `name="pwd"`），适配器据此判断登录失败
2. **查价**：`POST {base}/straight/straightBestPrice/list.action`（表单，Referer 为 `/straight/PriceList.shtml`）
   - 字段：`countCode`=国家代码（如 US）、`hawbTypeId`=2 包裹 / 1 文件（`packing=DOC` 时传 1）、`type`=ALL 所有渠道（可配 `channel_type`）、`wt`=重量 KG
3. **响应是 JSP 渲染的 HTML 表格**（不是 JSON）：表头 12 列——序列、渠道代码、渠道名称、是否换发票、国家、重量、单价、挂号费、燃油率%、排仓费、旺季/紧急附加费、费用(含燃油)；每个数据行（`<tr class="text-c">`，12 个 `<td>`）后面紧跟一个 `<tr class="text-l" style="display:none">` 的「说明：…」备注，取作 `remarkList`
4. **字段映射**：`code→productCode`、`name→productName`、`feeCols 单价×重量→chargeYf`、`燃油率%→fuelRate`、`挂号费+排仓费+旺季/紧急附加费→otherfeeStandard / otherfeeList`、`费用(含燃油)→totalChargeStandard`、`费用(含燃油)÷重量→totalChargeUnitSum`、`standardCur=RMB`
   - 实测（US、20KG）：费用(含燃油) ≈ 单价×重量 + 挂号费 + 排仓费 + 旺季/紧急附加费（误差 < 0.1 元，页面四舍五入），说明「单价」本身已含燃油（燃油率% 仅作展示），所以 `fuelCharge` 留空
5. **页签归类**：渠道代码/名称含 DHL → DHL；FEDEX / 联邦 → FEDEX；UPS → UPS；其余 → 专线
6. **收费重近似**：页面只收一个「重量 KG」，适配器按 `收费重 = max(实重, 体积CBM×1e6÷6000)` 计算（`vol_divisor` 可配）
7. 实测（美国，1 件 10KG 0.1CBM，WPX，收费重 16.67）：35 条渠道（FEDEX 32 / UPS 2 / DHL 1），最低「(美西) 香港联邦代理FEDI(IE)报价」1232.92 元（单价 73.96）

### 6. 超润（type = chaorun）

`adapters/chaorun.py` 是从浏览器抓包还原的超润「K5 客服系统」（JSP 老站）适配器：

1. **登录**：`GET {base}/nclient/Logon?action=getIsNeedCaptcha` → JSON（当前返回 `{}`，`publickey` 为空＝不需要验证码）；若返回 RSA 公钥则把密码按 JSEncrypt 方式（PKCS#1 v1.5）加密后 base64 再提交
   `POST {base}/nclient/Logon?action=logon`（表单 `language=zh_CN`、`userid`、`password`）→ 302 到 `/nclient/Logon?action=initMenu` 后台框架页；会话靠 JSESSIONID cookie，登录失败时返回的仍是登录页（含 `n_login_form`）
2. **查价**：`POST {base}/nclient/CClientPrice?action=getAnalyse&isPage=1&pageflag=1`（表单）
   - `orgLookup.country`=国家代码（如 US）、`orgLookup.countryname`=国家中文名（如 美国）
   - `weight`=实重 KG；`rwtype`=材积类型（0 长宽高 / 1 立方米 / 2 除5000 / 3 除6000），`rwvalue`=立方米数，适配器在体积>0 时用 `rwtype=1`、`rwvalue=体积CBM`，否则 `rwtype=0`
   - `goodstype`=WPX 包裹 / DOC 文件 / PAK PAK袋；`ptypeid`=物品类别（空=全部）；`logistic`=业务类型（空=全部，可用配置筛）；`city`/`post`=城市/邮编；`logisticflag=1`
3. **响应是 JSP 渲染的 HTML**：`<table class="tablelist">` 表头 15 列——渠道简写、目的地、结算重量、材积除、重量段、单价、燃油附加、金额、渠道加收、预计递送时间、可走物品、燃油费、报价备注、特殊备注、渠道限制；每个数据行后面跟隐藏的「报价备注/特殊备注/渠道限制」文本和「渠道加收明细表」（条件、应收费用类别、币别、金额、计算公式）
4. **字段映射**：`渠道简写→productName/productCode`、`金额→chargeYf / totalChargeStandard`、`金额÷结算重量→totalChargeUnitSum`、`单价→formulaYf`、`燃油附加→fuelRate`（页面显示的是燃油系数，如 1.39；单价已含燃油，不单列燃油金额）、`渠道加收→otherfeeStandard`、加收明细→`otherfeeList`（条件写进 remark）、`备注/限制→remarkList`、`standardCur=RMB`
   - 实测：「金额 = 单价 × 结算重量」；「渠道加收」是满足条件才会收的附加费合计（未计入金额），提醒文字写进备注
5. **页签归类**：渠道简写含 DHL → DHL；FEDEX / 联邦 → FEDEX；UPS → UPS；其余 → 专线
6. **结算重量**由对方按各渠道自己的材积除数（「材积除」列，5000/5800/6000/7000 等）从「实重 + 立方米」算出，不需要本地折算
7. 实测（美国，1 件 10KG 0.1CBM，WPX，rwtype=1）：26 条渠道（UPS 25 / FEDEX 1），最低「大陆UPS红单7000」1103.02 元（结算重 14.5，单价 76.07），耗时约 2 秒

### 9. 十系统融合实测（美国，1 件 10KG 0.1CBM，WPX）

| 系统 | 渠道数 | 有效数 |
|---|---|---|
| 凯利德·跨境Q5 | 305 | 58 |
| 祺胜·易抵达 | 99 | 30 |
| 冠誉 | 94 | 17 |
| 乐凯龙 | 98 | 31 |
| 鼎泰达 | 102 | 11 |
| 航宇 | 21 | 21 |
| 永恒泰 | 62 | 62 |
| 均辉 | 35 | 35 |
| 超润 | 26 | 26 |
| 一代 | 31 | 31 |
| **合计** | **873** | **322** |

最低总价 841.0 元（航宇「UPS进口到香港红单特惠价（5000）」，单价 50.45），一次全量查价约 39 秒（各家顺序查询，易抵达系 websocket 推送最慢）。

### 7. 一代（type = yidai）

`adapters/yidai.py` 是从浏览器抓包还原的一代「OMS 运费查询」（https://erp.1st56.com ，Angular SPA，接口都走 `/api`）适配器：

1. **登录**：`POST {base}/api/admin/login`（表单 `username` / `password`）→ `{code:200, data:"<JWT>"}`；后续请求带 `authorization: <JWT>`（不带 Bearer）、`currentorg: <JWT 里的 org，如 01>`、`currentsys: oms`
2. **发起查价**：`POST {base}/api/client-server/queryPrice/search`（JSON）
   `{"quotationType":"0","areaType":"0","countryCode":"US","city":null,"postcode":null,"amazonCode":null,"quantity":1,"countWeightType":"0","weight":10,"pagType":"1","bussinessTypeList":["0","1","2"],"time":null,"supplierId":null,"channelId":null,"pcsList":[],"recipientReq":{},"returnErrorFreight":0}`
   - `countWeightType`：0 计费重(KG) / 1 方数(CBM)——实测方数模式返回「无可用渠道！」，所以统一用计费重
   - `pagType`：0 文件 / 1 包裹 / 2 包裹袋（对应 WPX/DOC/PAK）；响应 `data.query_price_id`
3. **取结果表**：`POST {base}/api/itable/fetch-rows`（JSON）`{"startRow":0,"endRow":1000,"tableId":"clientQueryprice","filterModel":{"query_price_id":{"type":"equals","filterType":"set","values":["<query_price_id>"]}}}` → `data.data[]` 每条一个渠道
4. **字段映射**：`channel_name→productName`、`channel_code→productCode`、`carrier→productCategoryName / 页签`、`weight→weig`、`volume_divisor→divSize`、`freight_amount→chargeYf`、`freight_fuel_amount→fuelCharge`、`fuel_rate`（"38.25%"→0.3825）、`conversion_amount→totalChargeStandard`（折算总费用）、`unit_conversion_amount→totalChargeUnitSum`、`details.priceDetailList[]→otherfeeList`（除「运费」外的费用项，charge = amount + fuelAmount）、`otherfeeStandard = conversion_amount − freight_amount − freight_fuel_amount`、`channel_remarks→remarkList`、`standardCur=CNY`
   - 实测：折算总费用 = 运费 + 运费燃油 + 各附加费（金额 + 燃油），逐条核对一致
5. **页签归类**：carrier 含 DHL → DHL；FedEx → FEDEX；UPS → UPS；其余（3PE 等）→ 专线
6. **收费重近似**：接口只收一个「计费重」，适配器按 `max(实重, 体积CBM×1e6÷6000)` 折算（`vol_divisor` 可配）
7. 实测（美国，1 件 10KG 0.1CBM，WPX，收费重 16.67）：31 条渠道全部有效（FEDEX 15 / DHL 7 / UPS 7 / 专线 2），最低「韩国UPS美国大货特惠价/5500」1228.0 元，耗时约 2 秒

### 8. 接入其他物流系统（type = generic_http）

**只需要在 `config/systems.json` 的 `systems` 数组里加一个 `generic_http` 配置**（完整模板见 `config/systems.example.json` 里的 `other_sys`），把 `enabled` 设为 `true` 重启服务即可。

配置字段：

| 字段 | 说明 |
|---|---|
| `base_url` | 对方系统根地址 |
| `auth.type` | `none` 不鉴权；`bearer` 固定 token；`header` 固定请求头；`login` 账号密码登录换 token（`login_url`/`login_body`/`login_token_path`/`header`/`prefix`/`username`/`password`） |
| `quote.url` / `quote.method` | 查价接口路径与方法 |
| `quote.body` | 请求体模板，占位符 `{destCode}` `{destName}` `{destId}` `{actual}` `{volcbm}` `{pcs}` `{goodsType}` `{productLargeId}` `{reZip}` `{reCity}` `{reState}` `{reAddr}` `{reWhCode}` `{withStatId}`；整值占位符保留原类型（数字仍是数字） |
| `quote.list_path` | 报价数组在响应里的路径（点号路径，如 `data.list`） |
| `quote.exception_field` | 异常原因字段名（为空表示都有效） |
| `quote.unavailable_list_path` / `unavailable_reason_field` / `unavailable_name_field` | 可选：把「不可用渠道数组」折算成异常条目 |
| `quote.mapping` | 我方统一字段 ← 对方字段路径；以 `$` 开头表示从响应根对象取值（如 `$query.countryName`） |
| `quote.otherfee_mapping` | 附加费明细字段重映射（我方字段 ← 对方字段路径） |
| `quote.tab_filter` | 页签过滤：`fields` 参与匹配的字段 + `by_product_large_id`（页签 ID → 关键词列表） |
| `meta` | 下拉选项数据（产品大类/转运仓/目的地/FBA 仓库/货物类型/包装类型），不填则用空列表 + 默认 PH/WPX |

**最简单的提供方式**：在浏览器里打开对方系统，按 F12 → Network，把一次「登录」请求和一次「查价」请求的 **请求 URL、请求头、请求体、响应 JSON 样例** 复制出来发给我，我就能照着填好 `generic_http` 配置（如果像易抵达这样是 websocket 推送或带签名头，就需要单独写专用适配器）。注意不要提供验证码类登录（需人工拖动拼图的登录方式无法自动化）。

## 接口说明（本系统后端）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/systems` | 已配置的数据来源列表（kld、itdida、guanyu、lkl、dtd、hangyu、yht、junhui、chaorun、yidai） |
| GET | `/api/meta?system=kld` | 下拉选项数据（产品大类/转运仓/目的地/FBA 仓库/货物类型/包装类型）；页面只用 kld 的元数据，易抵达用 `destCode`/`destName` 查目的地 |
| POST | `/api/quote` | 查价。请求体：`{systems:["kld","itdida"], productLargeId, destId, destCode, destName, withStatId, statCode, statName, pcs, actual, volcbm, packing, goodsTypes, reZip, reCity, reState, reAddr, sortType}`；返回每个系统的 `results`（含异常统计）+ 合并后的 `quotes`（带评分与最优标记）+ `aggregate` |

`systems` 不传或传空数组时不查任何系统。查易抵达平台（祺胜/冠誉/乐凯龙）时目的地用 `destCode`/`destName`（如 `US` / `美国`）；跨境Q5 平台（凯利德/鼎泰达）用 `destId`/`withStatId`，鼎泰达会按 `destCode`/`statCode`/`statName` 自动换算成自己的编号。

## 目录结构

```
报价比价系统/
├── app.py                  # FastAPI 后端（接口 + 静态页面托管）
├── requirements.txt        # 运行依赖（requirements-dev.txt 另含 pytest）
├── Dockerfile              # 容器镜像（监听 $PORT，本地默认 8010）
├── render.yaml             # Render Blueprint（一键部署到 Render）
├── .devcontainer/
│   └── devcontainer.json   # GitHub Codespaces：自动装依赖、启动服务、公开 8010 端口
├── scripts/
│   └── start_codespace.sh  # Codespaces 后台启动脚本（端口已占用则不重复启动）
├── deploy/huggingface/
│   ├── README.md           # Hugging Face Space 配置（sdk: docker, app_port: 8010）
│   ├── Dockerfile          # Space 镜像：克隆本仓库 main 并启动服务
│   └── deploy.py           # 一键创建 Space、上传文件、写入账号 secret
├── adapters/
│   ├── base.py             # 适配器基类、字段归一化、评分、排序
│   ├── kld.py              # 跨境Q5 实时接口适配器（含 sign/token 算法）
│   ├── itdida.py           # 易抵达平台适配器（祺胜·易抵达 / 冠誉 / 乐凯龙，含 websocket 推送、摘要头算法）
│   ├── kuajingv5.py        # 跨境V5 平台适配器（航宇 / 永恒泰，含 sign/token 算法）
│   ├── junhui.py           # 均辉适配器（表单登录 + HTML 表格解析）
│   ├── chaorun.py          # 超润（K5 客服系统）适配器（表单登录 + HTML 表格解析）
│   ├── yidai.py            # 一代（OMS 运费查询）适配器（JWT 登录 + queryPrice/search + fetch-rows）
│   ├── generic.py          # 通用 HTTP 适配器（配置驱动，接入其他系统用）
│   └── __init__.py         # 适配器注册：kld / itdida / kuajingv5 / junhui / chaorun / yidai / generic_http
├── config/
│   ├── systems.json        # 数据来源配置（kld/itdida/guanyu/lkl/dtd/hangyu/yht/junhui/chaorun/yidai；账号密码留空，用环境变量或 systems.local.json）
│   ├── systems.local.json  # （本机创建，已 gitignore）本地账号密码，按 id 覆盖 systems.json
│   └── systems.example.json# 各字段说明 + 其他系统模板
├── data/
│   └── meta/*.json         # 产品大类/仓库/目的地/FBA 仓库元数据缓存（按系统 id 分文件，如 kld_meta.json、dtd_meta.json）
├── static/
│   └── index.html / app.js / style.css
├── docs/
│   └── 融合结果_kld_itdida.png  # 页面效果截图（美国 1 件 10KG 0.1CBM 双系统融合结果）
└── tests/test_api.py       # 离线用例（合成数据 + mock）+ 实时用例（自动跳过条件）
```

## 已知限制

- 各家接口目前都没有可用的「参考时效」字段，页面显示「未设置时效」，时效分统一按 60 计。
- 冠誉、乐凯龙与祺胜·易抵达是同一套易抵达平台的不同公司子域名，鼎泰达与凯利德是同一套跨境Q5 平台的不同公司；如果对方平台升级协议，适配器需要同步调整。
- 鼎泰达的仓库只有「总部 / 打单客户」，没有凯利德的「福永仓」；查询时用鼎泰达自己的目的地编号（US → 199614），仓库不传别家公司的编号。
- 跨境V5（航宇/永恒泰）的查价接口只接收一个「收费重」，适配器按 `max(实重, 体积CBM×1e6÷6000)` 折算（`vol_divisor` 可配），与各渠道自己的材积除数（5000/5500/6000 等）会有差异。
- 易抵达按单件长宽高计抛，本系统只有总体积，用正方体近似（见上文），计费重可能比实际长条尺寸略大。
- 易抵达有频控（短时间连续查价会返回「请求过于频繁」），适配器自动等待重试；一次查价约 5 秒，两个系统并行/顺序查询时页面等待时间约 6~8 秒。
- 易抵达的查价会话/令牌只在内存中，服务重启后重新登录；账号密码只从环境变量或本地配置文件读取，不会写入代码。
- kld 实时接口依赖对方系统可用性和账号状态。
- 货物类型代码中只有「普货 = PH」是实测确认的；易抵达接口不区分货物类型（传了也不影响结果），其余代码来自 kld 响应中的 `usableGoodsTypes` 字段推断，使用前建议在页面上试查一次确认。
- 「更多条件」四项（邮编/城市/州省/地址）会原样传给 kld 接口；易抵达接口暂未使用这四项（只按国家查价）。
