# 中文电商售后 Agent

功能概况、数据口径与验收进度见 [项目说明](docs/项目说明.md)。

## 第四阶段验收

[验收报告与离线复跑](docs/phase4/README.md) · [脱敏展示](docs/phase4/presentation.md)

本仓库收录 V2 物流恢复修订，保留模型原始提议、服务端复核和回执。固定 A 组合成场景下，V2 常规业务通过 34/34，必需判断通过 23/23。未进行生产部署。

## 从 GitHub 克隆后运行

在 Windows PowerShell 中进入克隆目录，用 Python 3.11 生成一套独立的全虚构数据，再启动双面板。离线演示使用 Python 标准库，无需模型密钥。

```powershell
py -3.11 -X utf8 src/synthetic_demo.py --output .local/github-demo
py -3.11 -X utf8 src/commerce_portal.py --db .local/github-demo/commerce.sqlite --port 0
```

打开终端显示的本机网址。虚构买家和企业账号的登录凭证由本机生成，见 `.local/github-demo/accounts.json`。用 `BUY-001` 或 `BUY-002` 试用保温杯选品及跟单，用 `BUY-001` 下的 `ORD-9807` 体验退货。再次启动时可以沿用已生成的数据库。

克隆版包含源码、测试和项目文档。下文中的原始数据、冻结评估、候选 ZIP 与历史验收证据是原工作区的材料，相关命令需要对应本地文件。

```powershell
Push-Location src
py -3.11 -X utf8 -m unittest discover -s ../tests
Pop-Location
```

## 项目目录

从根目录查看开发任务、项目计划、验收标准、业务规则与当前状态。下面的命令默认从项目根目录运行。

| 文件夹 | 用途 |
|---|---|
| `src/` | Python 源码、命令行入口、数据库迁移和候选打包脚本 |
| `web/`、`tests/` | 网页资源、测试与浏览器验收依赖 |
| `数据/`、`evaluation/` | 原始资料与冻结评估 |
| `output/`、`outputs/` | 发布归档、报告与其他成果 |
| `docs/` | [原始计划书](<docs/中文电商售后 Agent 项目一开发与验收计划书.md>)与[开发交接](docs/CODEX_HANDOFF.md) |
| `skill文档/`、`.local/`、`.venv/` | 本地开发参考、运行与验收记录、Python 环境 |

先前发布的 ZIP 使用当时随包附带的 README。

## 登录后办理退换货

使用独立的退换货演示库，账号和密码取自同一套模拟快照的 `accounts.json`。从候选包解压运行时，种子路径使用 `demo/commerce.sqlite`，对应账号文件为 `demo/accounts.json`。

```powershell
python -X utf8 src/return_demo.py --db .local/return-demo/commerce.sqlite seed --source .local/commerce-release/seed/commerce.sqlite
python -X utf8 src/commerce_portal.py --db .local/return-demo/commerce.sqlite --port 60732
```

访客可查询通用政策。买家使用账号和密码登录后，在「退换货办理」核对订单、商品行和数量。演示买家 `BUY-001` 可以选择 `ORD-9807`（第 7 天）、`ORD-9808`（第 8 天）、`ORD-9814`（第 14 天）、`ORD-9815`（第 15 天）或 `ORD-9818`（实付待核实）。也可以在聊天里先发出明确申请，页面继续办理时沿用本次已登记时间。质量问题可以先用文字描述，提交后可附照片、视频或 PDF，每份最多 8 MB。历史订单缺少可审计的商品行收货或支付凭证时进入核实。

企业售后从「退换货申请」查看记录并核对寄回信息。买家寄回后填写运单。仓库、财务和支付模拟分别从本机操作入口推进。下面的 `$claim` 和 `$ticket` 分别改为网页上的退换货申请编号和仓库验收后生成的财务申请编号。每条仓库回执使用独立的事件编号。

```powershell
$claim = 1
$ticket = 1
$db = '.local/return-demo/commerce.sqlite'
python -X utf8 src/return_demo.py --db $db event warehouse $claim warehouse-received-1 received
python -X utf8 src/return_demo.py --db $db event warehouse $claim warehouse-accepted-1 accept
python -X utf8 src/aftercare.py --db $db finance approve $ticket
python -X utf8 src/aftercare.py --db $db finance refund $ticket
```

换货验收后，仓库用 `event warehouse $claim warehouse-resend-1 resend --value SIM-EXCHANGE-01` 提交补寄运单，买家确认收到后结案。财务补录可信实付后，可用 `event finance $claim finance-recheck-1 recheck_payment` 重新核算退款。仓库收货、验收和支付操作均使用本地模拟回执。

## 保温杯目标、购买和配送跟进

[AGENT_BUILD_TASK.md](AGENT_BUILD_TASK.md) 是当前开发入口。保温杯演示从既有双面板快照另建运行库。仓库中可用 `.local/commerce-release/seed/commerce.sqlite`，解压发布包后可用 `demo/commerce.sqlite`。

```powershell
python -X utf8 src/shopping_goal_demo.py --db .local/cup-demo/commerce.sqlite seed --source .local/commerce-release/seed/commerce.sqlite
python -X utf8 src/commerce_portal.py --db .local/cup-demo/commerce.sqlite --port 60721 --live
```

不带 `--live` 使用离线模型替身。带 `--live` 使用本机环境中的 `DEEPSEEK_API_KEY`。打开启动时显示的本机网址，用 `accounts.json` 中 `BUY-001` 或 `BUY-002` 的测试凭证登录。在对话里发送「我周五出差，想买个 200 元以内的保温杯，帮我挑一个，到货前替我盯一下」，再回复「周四晚上 8 点前」。两位虚拟买家分别有轻便和大容量的偏好记录。第三位 `BUY-003` 没有偏好记录。可以问「查看用了什么偏好」，也可以直接说明「这次送人」或纠正以前的偏好。

在「当前目标」选择一款，核对数量和总价后才能确认模拟购买。可关闭网页，服务进程继续按数据库中的下次检查时间跟进。模拟时钟从北京时间 2026-12-07 10:00 开始，由回放驱动。重新打开网页后，登录同一账号可查看跟进进度。演示中的库存、付款、运输和到货时间均为模拟值。

模拟订单付款后、出库前，可点「取消订单」或在对话中说「请取消这笔订单」。核对单号与金额后，点「确认取消订单」会锁定发货、恢复库存并生成一张待财务复核的退款申请。保留订单可关闭本次确认。已出库的订单可查询物流与适用的售后政策。

财务演示从另一个 PowerShell 窗口执行。将示例工单号 `1` 换成页面上的退款申请编号，登记后可在买家页面点击「刷新退款进度」。

```powershell
python -X utf8 src/aftercare.py --db .local/cup-demo/commerce.sqlite finance approve 1
python -X utf8 src/aftercare.py --db .local/cup-demo/commerce.sqlite finance refund 1
```

要手工回放，将下列命令中的 `<订单号>` 替换为页面显示的模拟单号。这些命令可在另一个 PowerShell 窗口执行。

```powershell
python -X utf8 src/shopping_goal_demo.py --db .local/cup-demo/commerce.sqlite clock 2026-12-07T16:00:00+08:00
python -X utf8 src/shopping_goal_demo.py --db .local/cup-demo/commerce.sqlite event <订单号> e-dispatch dispatch 2026-12-07T12:00:00+08:00
python -X utf8 src/shopping_goal_demo.py --db .local/cup-demo/commerce.sqlite event <订单号> e-pickup pickup 2026-12-07T13:00:00+08:00
python -X utf8 src/shopping_goal_demo.py --db .local/cup-demo/commerce.sqlite clock 2026-12-08T14:00:00+08:00
python -X utf8 src/shopping_goal_demo.py --db .local/cup-demo/commerce.sqlite event <订单号> e-transit transit 2026-12-08T13:05:00+08:00
```

如需看到停滞待办，推进到 12 月 8 日 14:00 后，等服务输出 `wake=timer`，随后再回放 `e-transit`。到达最后节点后，客户说「显示签收，我没收到」，企业售后可在「配送核查」认领并提交对客结论。客户确认取回后结案。

使用项目的 Python Playwright 环境，从干净快照回放 15 个离线浏览器用例。每次指定一个新的输出目录，结果含截图、服务日志、逐案动作和数据库结果。添加 `--live --cases A B restart` 可重跑真实模型重点场景。添加 `--baseline <解压后的1.3.0目录>` 可在同一个初始快照做对照。真实模型默认按无传输重试计分，另加 `--retry-transport` 可按应用的正常重试策略复测。

```powershell
.venv/Scripts/python.exe -X utf8 src/shopping_goal_acceptance.py --source .local/commerce-release/seed/commerce.sqlite --accounts .local/commerce-release/seed/accounts.json --output .local/cup-replay
```

复用原有 100 条模拟订单时，将 `--data` 指向历史原件。回放逐案创建内存数据库，按模拟事件测试确认、签收、跟进和售后。出库前取消与破损退款都验证财务审批和退款防重。历史首问和评分字段只保留在回放源文件中。

```powershell
python -X utf8 src/replay_simulated_orders.py --data 'data/simulated_orders_100.json' --output .local/cup-history/summary.json
```

## 启动 998 商品双面板发布包

在解压目录打开 PowerShell。使用 Python 3.10 或更高版本，双面板使用标准库。`demo/accounts.json` 含本机演示的买家 ID 和企业售后账号。把包中的模拟数据库复制到运行目录，原始快照留作校验与复现。

```powershell
py -3 -X utf8 src/candidate_release.py check
New-Item -ItemType Directory -Path .local -Force | Out-Null
if (-not (Test-Path .local/commerce.sqlite)) { Copy-Item demo/commerce.sqlite .local/commerce.sqlite }
py -3 -X utf8 src/commerce_portal.py --db .local/commerce.sqlite --port 0 --live
```

打开启动时显示的本机链接。访客可以查询商品参数、公开优惠券、配送和通用退换政策。查看本人购买记录或办理售后时，使用「买家登录」输入账号和密码。发送演示买家 ID 可带出登录入口。企业售后通过页面右上角的入口使用对应账号和密码登录。

点「帮我选商品」或直接说「想买手机，大容量、价格低」。助手用本地商品规格和模拟参考价或活动价筛选，解释首选与备选的差别。可以接着说「再便宜一点」或指定预算、存储门槛。没有同时符合的商品时，助手会说明并询问可放宽的条件。想自己查找时可用「查看商品目录」。

`--live` 使用 Windows 环境中的 `DEEPSEEK_API_KEY`。登录后的通用业务查询可由 DeepSeek V4.1 Flash 识别查询项目，实际商品、订单、付款、配送与优惠数据由本地服务读取。退换货的资格判断和状态推进由服务端处理。省略 `--live` 可离线运行。

访客可先问「有优惠券吗」，再回复商品名或 SKU。模拟店铺按商品规格和活动有效期查询，活动命中时说明使用门槛和截止日期，空档时回答暂无可用券。例如 `SKU-002` 有券，同款的 `SKU-098` 当前无券。优惠价按所问商品单独查询。双面板包含 998 个商品编号、6,000 笔订单、800 个虚拟买家、31 个省级配送政策及 70 笔七天样本。原项目的命令行、P1–P3 演示及验收入口见下文。

Windows 命令行原型使用 Python 3.10+ 和标准库。在项目根目录打开 PowerShell。首次配置时创建项目虚拟环境和本地运行目录。

```powershell
py -3 -m venv .venv
New-Item -ItemType Directory -Path .local -Force | Out-Null
```

自检和生成虚构订单可离线运行，无需安装第三方依赖。直接使用虚拟环境中的解释器即可。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/aftercare.py selftest
.\.venv\Scripts\python.exe -X utf8 src/aftercare.py --db .local/demo.sqlite demo
```

四个 Mix-ECom 原件可放在工作区的 `数据` 目录。使用候选包时，将下列命令的 `.\数据` 换成原件实际存放目录，保留数据库文件的 `.json.txt` 后缀。再次导入时为 `--db` 指定一个新的 SQLite 文件。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/aftercare.py --db .local/mix-ecom.sqlite import .\数据
.\.venv\Scripts\python.exe -X utf8 src/aftercare.py --db .local/mix-ecom.sqlite cases
```

### 导入购入的用户与订单 CSV

```powershell
.\.venv\Scripts\python.exe -X utf8 src/purchased_data.py --data .\数据 --db .local/purchased.sqlite
```

把两份 CSV 放在同一目录，`user.csv` 使用 GB18030，`order.csv` 使用 UTF-8。导入程序只创建新数据库。源字段保存在 `users` 与 `purchased_orders`，按 `user_id` 外键关联。业务查单使用 `orders`、`order_details` 和 `order_lines`。当前每笔订单一行，用源商品编号作为该订单内的商品行编号，按原下单日筛选。

`amount` 和 `price` 保留在源订单表。实付、币种和物流状态待核实，业务表留空，部分退货仅可进入人工核查。整单、物流与商家演示各自使用独立的虚构数据库，网页演示账号与购入数据的客户编号各自独立。

### 双面板售后演示

```powershell
.\.venv\Scripts\python.exe -X utf8 src/commerce_data.py --source .local/purchased.sqlite --output .local/commerce-demo
.\.venv\Scripts\python.exe -X utf8 src/commerce_portal.py --db .local/commerce-demo/commerce.sqlite --port 0
```

打开服务启动时打印的本机网址。买家选择「买家」，使用 `accounts.json` 中的买家 ID 和密码登录，先发送「查看我的订单」。例如，继续询问「查 ORD-0001 的物流」或「申请退货 1 件，原因是包装破损」。企业售后使用文件中 `staff` 的账号和密码，可查看买家、订单、对话、工单及商品规则表。浏览器会话对应一个身份，切换角色前先退出。

程序从购入库读取 60 笔样本，覆盖五个品类。样本中的源客户映射到六个虚构买家，订单分别编号。下单时间段映射到 2025–2026 年，并保留样本日内时间。姓名、年龄、地址和运单均为虚构数据。演示使用本地规则来回答买家查询，退换货需买家确认并进入人工核查。

规模版使用 `src/commerce_data.py --source .local/purchased.sqlite --output .local/commerce-6000 --orders-per-category 200 --buyers 800`。每个品类在六个时间段各抽取 200 笔订单，同一来源买家的订单归在同一虚拟 ID。启动网页时把数据库参数指向 `.local/commerce-6000/commerce.sqlite`，使用同目录的演示账号。映射工作簿每行代表一笔订单。

### 最近七天订单与分时优惠价

```powershell
.\.venv\Scripts\python.exe -X utf8 src/commerce_recent.py --source .local/commerce-6000/commerce.sqlite --output .local/commerce-recent-new --as-of 2026-12-06
.\.venv\Scripts\python.exe -X utf8 src/commerce_portal.py --db .local/commerce-recent-new/commerce.sqlite --port 0
```

以指定日期及之前六个自然日作为演示窗口。从规模版挑选 50 个虚拟买家的 70 笔订单，每笔选不同商品编号，优先覆盖不同商品名称。五个品类各 14 笔，其中 8 笔已到货、6 笔未到货。保留订单和运单归属，生成模拟物流时间、节点和地点。分时优惠价按商品编号生成，最近七天覆盖上述样本中 10 个不同名称的商品。优惠价仅供演示查询，订单已记录的金额保存在订单中。

用同一组演示账号登录七天版。买家可发送「最近七天订单」及「查 ORD-XXXX 的优惠价」。企业售后可切换「最近七天订单」和「分时优惠价」，在优惠价面板切换最近七天与全部时段。

### 三百商品目录与订单演示

```powershell
.\.venv\Scripts\python.exe -X utf8 src/commerce_catalog_data.py --source .local/purchased.sqlite --catalogue .local/commerce-6000/commerce.sqlite --output .local/commerce-300-new --as-of 2026-12-06
.\.venv\Scripts\python.exe -X utf8 src/commerce_recent.py --source .local/commerce-300-new/commerce.sqlite --output .local/commerce-300-recent-new --as-of 2026-12-06
.\.venv\Scripts\python.exe -X utf8 src/commerce_portal.py --db .local/commerce-300-recent-new/commerce.sqlite --port 0
```

从上一个目录保留五个品类各 60 个商品编号，优先覆盖全部商品名称。每个商品从购入库按时间均匀抽取 20 笔订单，生成新的 6,000 笔虚拟订单和 800 个买家。同一来源买家的订单归在同一虚拟 ID 下。手机参数、香型、容积等规格为模拟值。买家选定本人订单后可查「商品参数」，企业售后可查看「模拟商品规格」。

### 998 个商品与广州配送政策

```powershell
.\.venv\Scripts\python.exe -X utf8 src/commerce_shipping.py --source .local/commerce-recent-final/commerce.sqlite --output .local/commerce-998-shipping-new
.\.venv\Scripts\python.exe -X utf8 src/commerce_portal.py --db .local/commerce-998-shipping-new/commerce.sqlite --port 0
```

该演示从原 998 个商品、6,000 笔订单及七天场景的数据库副本生成，沿用同一组演示账号。商品参数为模拟值。以广东广州为发货地，按大陆 31 个省级地区登记包邮、模拟运费和出库后预计送达区间。买家可直接问「发往新疆包邮吗，几天到」，或根据本人订单查询商品参数、预计到货和优惠券。订单有出库节点时，预计到货日期以该模拟出库日加上目的省份的时效区间计算。企业售后工作台可查看完整配送政策。

买家可以发送「查我买的手机参数、运费、预计到货和优惠券」，也可以直接输入完整商品名或 SKU。找到多笔本人订单时，按订单号、SKU、下单日期和状态选择一笔，助手接着回答原问题。选定订单后可以发送「申请退货一件」，再到「退换货办理」核对商品、数量并提交。

### 恢复验收案例

在工作区验证 D2 冻结快照，再将一个开发案例恢复到新 SQLite 文件。恢复命令会拒绝已存在的数据库。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/prepare_evaluation.py freeze --check
.\.venv\Scripts\python.exe -X utf8 src/prepare_evaluation.py restore --split dev --case 000000_a --db .local/d2-dev-000000_a.sqlite
```

用外部原件目录运行冻结校验时，给 `freeze --check` 加上 `--source <原件目录>`。

冻结快照的演示客户为 `case-customer`。用例的客户轮次和操作位于 `evaluation/inputs/`。评分条件位于 `evaluation/scoring/`，用法见 [ACCEPTANCE_CASES.md](ACCEPTANCE_CASES.md)。

### 连接真实模型

真实模型联调从虚构订单库开始。D5 选用 DeepSeek 官方 API 的 DeepSeek-V4.1-Flash-1017，对应模型 ID `deepseek-flash`，Base URL 为 `https://api.deepseek.com`。只使用 DeepSeek 时，在本机运行环境设置 `DEEPSEEK_API_KEY` 即可。若同时配置了其他模型的 `OPENAI_*` 环境变量，可在当前 PowerShell 会话明确指定此项目的端点和模型。

```powershell
$env:OPENAI_BASE_URL = 'https://api.deepseek.com'
$env:OPENAI_MODEL = 'deepseek-flash'
```

请求官方 DeepSeek 端点时关闭思考模式，以便沿用现有的工具回执格式。使用其他兼容端点时，设置对应的 `OPENAI_BASE_URL`、`OPENAI_MODEL` 和 `OPENAI_API_KEY`。

网页和交互式命令行遇到暂时连接中断时，会短暂等待并重试同一次模型请求一次。鉴权和余额错误直接返回失败。两次请求均失败时，网页仍提供手动重试入口。留出评估按单次请求规则记录首次结果。

对于明确询问当前订单能否取消的消息，服务直接核对本人订单与物流后说明能力范围。明确申请售后且订单和原因可从当前会话核实时，模型漏起草可由服务补草稿。两种路径均保留工具回执，确认建单仍由客户独立操作。

明确为一笔可定位的本人订单申请售后后，紧接着说明物流多久未更新，可以继续起草。草稿按客户描述记录原因，客户确认后才创建工单。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/aftercare.py --db .local/demo.sqlite chat demo
```

在命令行可用 `/选单 T102` 选择背包订单，用 `/取消` 撤销待确认草稿。确认时输入界面给出的 `/确认 <草稿编号>`。新一轮客户消息会使前一张待确认草稿失效。成功确认后，在同一会话重试相同编号会拿到原工单回执。

D5 可以运行下面两条命令，分别验证虚构订单闭环和八条冻结开发用例。每次运行选择新输出目录。每轮回答、工具回执和数据库差异随结果保存，开发集的自然语言回答需对照逐轮评分条件复核。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/verify_deepseek.py demo --output .local/d5-demo-new
.\.venv\Scripts\python.exe -X utf8 src/verify_deepseek.py dev --output .local/d5-dev-new
```

### 候选版与留出验收

从 ZIP 解压的目录运行候选校验。首次留出验收需本机配置 `DEEPSEEK_API_KEY`，使用新输出目录。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/candidate_release.py check
.\.venv\Scripts\python.exe -X utf8 src/verify_deepseek.py holdout --output .local/holdout-first
```

留出脚本按冻结顺序运行全部 12 条。首次尝试的接口错误计入分母。脚本记录每轮回执、耗时和数据库终态，完整通过率需离线复核事实与交互条件后统计。

对已运行过的留出案例复测时，给 `holdout` 加 `--regression` 并指定新的输出目录。回执和摘要会标为 `holdout-regression`，沿用单次请求计分规则。

真实模型网页验收使用独立虚构数据库。先安装下文的浏览器验收依赖并校验候选包。本机环境配置 DeepSeek 密钥后，在一个 PowerShell 窗口启动 `--live` 服务，在另一个窗口运行验收脚本。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/aftercare_web.py --live --port 8768 --db .local/live-web-new/demo.sqlite
```

```powershell
.\.venv\Scripts\python.exe -X utf8 tests/live_web_acceptance.py --url http://127.0.0.1:8768 --db .local/live-web-new/demo.sqlite --output .local/live-web-new/evidence
```

### 离线服务测试

```powershell
Push-Location src
try { ..\.venv\Scripts\python.exe -X utf8 -m unittest discover -s ../tests -v }
finally { Pop-Location }
```

`Conversation` 是命令行和后续网页后端的共用入口。调用方建立绑定可信客户身份的 `Session`，单轮对话返回回复、工具回执、选中订单和有效草稿。选单、取消和确认各有独立方法。对话和草稿保存在当前会话对象中，工单和账本存入 SQLite。

### 启动中文售后网页

在项目目录启动本机服务后，用浏览器打开 [售后服务台](http://127.0.0.1:8765/)。默认使用离线演示响应，初次使用该路径时会创建虚构订单库。命令行和网页共用 `src/aftercare.py` 的业务服务。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/aftercare_web.py --db .local/web-demo.sqlite
```

在网页上选择背包 T102，点「申请售后」，补完原因并发送。草稿出现后可取消或确认，右栏会显示查询和工单回执。刷新保留当前服务进程内的会话。切换演示客户会开始新会话，已提交的工单仍可由订单所有者查回。

配置本机模型密钥后可用 `--live` 启动真实模型模式。离线模式下发送「模拟超时」可以体验失败重试。服务只监听本机回环地址。

### 本机财务模拟

先在网页确认一张售后工单。下例使用同一个演示库和工单 1，实际操作时以 `finance report` 中的编号和实付金额为准。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/aftercare.py --db .local/web-demo.sqlite finance report
.\.venv\Scripts\python.exe -X utf8 src/aftercare.py --db .local/web-demo.sqlite finance approve 1
.\.venv\Scripts\python.exe -X utf8 src/aftercare.py --db .local/web-demo.sqlite finance refund 1
```

`approve` 记录核对后的人民币实付，`refund` 登记全额模拟退款。重复登记返回同一笔账本金额。客户选中该订单后，可在网页查询模拟退款状态和登记金额。

### P0 核验与 P1 部分退货

使用独立数据库启动虚构样例。客户可以输入「上个月买了两件，想退一件」，选择匹配的订单，核对商品行、件数和预估退款。修改件数后需要重新核算并确认。财务继续使用 `finance report`、`approve`、`refund`，未登记的申请可以由操作员 `finance reject` 或由订单客户撤销。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/audit_p0.py --output .local/p0-audit.json
.\.venv\Scripts\python.exe -X utf8 src/aftercare_web.py --partial-demo --db .local/partial-demo.sqlite
```

审核已有数据库时，可以先迁移到新路径。原数据库留作回退，恢复时让旧版连接原数据库。端口参数 `--port` 可用于同时打开独立实例。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/aftercare.py --db .local/migrated.sqlite migrate-copy .local/web-demo.sqlite
```

### P2 物流跟进演示

使用新数据库启动网页，选择「物流演示包裹 T401」。在另一个 PowerShell 窗口用同一数据库回放。运行时间由 `logistics advance` 推进，达到规则时自动巡查。已打开的订单可点击「刷新物流」，新会话直接显示已记录的跟进。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/aftercare_web.py --logistics-demo --port 8778 --db .local/logistics-demo.sqlite
```

```powershell
$py = '.\.venv\Scripts\python.exe'
$demoDb = '.local/logistics-demo.sqlite'
& $py -X utf8 src/aftercare.py --db $demoDb logistics event T401 pay payment 2026-01-01T00:00:00+08:00
& $py -X utf8 src/aftercare.py --db $demoDb logistics advance 2026-01-01T01:00:00+08:00
& $py -X utf8 src/aftercare.py --db $demoDb logistics event T401 dispatch dispatch 2026-01-01T00:30:00+08:00
& $py -X utf8 src/aftercare.py --db $demoDb logistics event T401 pickup pickup 2026-01-01T01:00:00+08:00 --note '已批准退款'
& $py -X utf8 src/aftercare.py --db $demoDb logistics advance 2026-01-02T01:00:00+08:00
& $py -X utf8 src/aftercare.py --db $demoDb logistics advance 2026-01-02T03:00:00+08:00
& $py -X utf8 src/aftercare.py --db $demoDb logistics event T401 transit transit 2026-01-02T02:00:00+08:00
& $py -X utf8 src/aftercare.py --db $demoDb logistics event T401 delivery delivered 2026-01-02T03:00:00+08:00
```

签收后，在网页选择「报告未收到」，取回包裹后选择「确认已取回」。也可运行 `src/aftercare.py --db <数据库> chat demo`，使用 `/查物流 T401`、`/报告未收到 T401`、`/确认取回 T401`。这三条命令可离线运行。纯命令行演示可用 `logistics seed` 初始化虚构订单和时钟。

浏览器回归由 `tests/web_logistics.py` 的 `stall`、`resume` 两阶段组成。先用 `--logistics-demo` 启动并运行 `--phase stall`，停止服务，再指向同一数据库重新启动并运行 `--phase resume`。两次都传入 `--url`、`--db`、`--output`，保留截图、日志及数据库快照核对结果。

### P3 商品比较与商家简报

在新测试库启动客户网页，打开「商品比较」选择两款商品，也可在聊天输入「比较青禾通勤包和远山轻行包」。目录来源和店铺政策来源随比较结果展示，缺失的资料显示待核实。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/aftercare_web.py --catalog-demo --port 8781 --db .local/catalog-demo.sqlite
```

商家简报在另一个 PowerShell 窗口启动，在本机分别访问绑定店铺的端口。店铺由启动参数绑定，共用上一步的虚构数据库。首次打开简报时退款为 0，按现有客户确认和财务审批流程登记模拟退款后，可在商家页刷新核对。

```powershell
.\.venv\Scripts\python.exe -X utf8 src/aftercare_web.py --merchant-demo shop-a --port 8782 --db .local/catalog-demo.sqlite
.\.venv\Scripts\python.exe -X utf8 src/aftercare_web.py --merchant-demo shop-b --port 8783 --db .local/catalog-demo.sqlite
```

纯命令行可先运行 `src/aftercare.py --db <数据库> catalog-demo`，然后在 `chat demo` 使用 `/商品目录`、`/对比商品 P501 P502`，或运行 `src/aftercare.py --db <数据库> merchant-brief shop-a` 读取本店汇总。P3 浏览器回归 `tests/web_catalog.py` 传入 `--url`、`--merchant-a`、`--merchant-b`、`--db`、`--output`，使用全新的虚构案例库，测试会创建演示工单并登记模拟退款。

### 浏览器验收

网页启动仅需 Python 标准库。验收另外使用 Python Playwright 1.65.3 和本机 Microsoft Edge。使用新测试库运行浏览器验收，验收脚本将执行财务审批及模拟退款。

```powershell
.\.venv\Scripts\python.exe -m pip install -r tests/requirements-web-test.txt
.\.venv\Scripts\python.exe -X utf8 'skill文档/webapp-testing/scripts/with_server.py' --server '.venv\Scripts\python.exe -X utf8 src/aftercare_web.py --port 8767 --db .local/web-check-new/demo.sqlite 2> .local/web-check-server.log' --port 8767 -- '.venv\Scripts\python.exe' -X utf8 tests/web_acceptance.py --url http://127.0.0.1:8767 --db .local/web-check-new/demo.sqlite --output .local/web-check-new
```

项目工作区的开发约定见 `AGENTS.md`。
