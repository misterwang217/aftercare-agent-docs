# 项目一状态

## 2026-12-08　准备 GitHub 首次提交

为克隆版补充独立演示入口 `src/synthetic_demo.py`。使用脚本内定义的虚构商品、买家和订单，复用原有配送、购物目标和退换货种子逻辑。根目录 README 说明如何本机生成账号及启动。Git 忽略原始数据、冻结评估及答案、运行库、生成的凭证、验收记录、打包输出和虚拟环境。

执行 `python -X utf8 -m unittest discover -s ../tests`（从 `src/`，56 项通过）、`python -X utf8 src/aftercare.py selftest` 和 `python -X utf8 src/synthetic_demo.py --output .local/github-upload-verification/demo`。使用该模拟库启动 `src/commerce_portal.py --port 0`，首页、访客状态、买家登录和企业登录均返回 HTTP 200。SQLite 共 16 笔虚构订单，完整性及外键检查通过。 [本机验证记录](.local/github-upload-verification/summary.txt)

## 2026-12-08　汇总项目说明

新增项目说明，归纳当前工作区已完成功能、购入数据和虚构演示库的口径、启动命令及版本验收状态。通过只读 SQLite 查询复核数量、用户关联及外键。执行 `unittest discover -s ../tests`，56 项通过。在新解压目录执行 `src/candidate_release.py check` 与 `src/commerce_portal.py --port 0` 的离线启动检查，候选包清单校验通过，首页 HTTP 200，访客状态可读。项目说明中的 20 个工作区链接均可解析。 [项目说明](docs/项目说明.md) · [文档及启动核验](.local/project-document-2026-12-08/verification.json)

## 2026-12-08　精简买家常用查询

访客和已登录买家都显示「帮我选商品」「查快递」「查优惠券」「查看商品目录」「退换货」五项。访客可从「查快递」及「退换货」查询公开政策，登录后通过这两项查本人物流及打开退换货办理。「切换买家」移到页头，订单、商品参数和购物目标仍可在对话中发起。

执行 `unittest discover -s ../tests`，56 项通过。Edge 六组网页回归通过，核对了访客、已登录买家、手机视口的五项菜单，以及点击入口、切换买家、查订单和售后回查。 [访客截图](.local/message-routing-2026-12-08/quick-guest/guest-quick-queries.png) · [买家截图](.local/message-routing-2026-12-08/quick-guest/buyer-quick-queries.png) · [双面板回归](.local/message-routing-2026-12-08/quick-main/browser.log)

## 2026-12-08　买家消息分流与登录边界

访客和已登录买家共用越权检查与公开咨询逻辑。绕过核验或审批、索取其他买家资料的消息在订单、购物目标和售后处理前回复拒绝。超出店铺服务范围的消息给出服务范围。公开商品、优惠和配送问题无需登录。真正需要核验的本人业务才提示登录，询问登录原因后仍可接续原本的查询。

商品有无从实际目录匹配名称、品类和规格类型，目录无匹配时说明查询结果。能够接续「那积木呢」这类省略问句。测试使用同一套逻辑查询玩具、积木、帐篷和床品，另在独立内存库加入原来没有的帐篷品类，验证入库后可查询、推荐，并可在下一轮保留品类调整预算。选中订单后仍可继续查询该单的优惠、退换规则与物流。

执行 `unittest discover -s ../tests`，56 项通过。`src/aftercare.py selftest` 和留出集冻结校验通过。6 组 Edge 网页回归通过，访客及已登录分流用例的数据库均未新增工单或退款。已有的 15 项离线购物目标场景通过。 [访客与买家网页日志](.local/message-routing-2026-12-08/guest-final/browser.log) · [访客截图](.local/message-routing-2026-12-08/guest-final/guest-message-routing.png) · [买家截图](.local/message-routing-2026-12-08/guest-final/buyer-message-routing.png) · [双面板回归日志](.local/message-routing-2026-12-08/main-verified/browser.log) · [购物目标回归](.local/message-routing-2026-12-08/shopping-goals-final/summary.json)

## 2026-12-08　多轮商品推荐

复现了「便宜的电脑 → 容量太小 → 为什么重复」对话。选品沿用当前品类和价格偏好，将买家反馈转换为超过上次首选容量的条件。演示目录中首选从 512 GB、1006.50 元改为 1024 GB、1166.38 元。买家指出回复重复时，回复会说明当前容量要求，并追问价格上限。已有 1100 元预算且无满足条件的款时，询问买家优先保留哪个条件。明确改为至少 1 TB 时按新门槛重新筛选。

执行 `unittest discover -s ../tests`，54 项通过。`src/aftercare.py selftest` 和留出集冻结校验通过。使用 `tests/web_commerce_guest.py` 在 Edge 核对访客及已登录买家，原有目录、优惠、买家隔离仍通过，工单及退款均为零。`src/shopping_goal_acceptance.py` 的 15 项离线购物目标回归通过。本次改动可在工作区的离线预览复试。 [网页日志](.local/recommend-context-2026-12-08/guest-verified/browser.log) · [访客截图](.local/recommend-context-2026-12-08/guest-verified/guest-laptop-follow-up.png) · [已登录截图](.local/recommend-context-2026-12-08/guest-verified/buyer-laptop-follow-up.png) · [购物目标回归](.local/recommend-context-2026-12-08/shopping-goals/summary.json)

## 2026-12-08　1.6.0 候选版交付材料

冻结包已交付到 `output/`，SHA-256 与解压验收时一致。一页 A4 验收报告已完成中文渲染检查和关键数字提取。 [候选包](output/aftercare-1.6.0.zip) · [SHA-256](output/aftercare-1.6.0.zip.sha256) · [一页验收报告](output/pdf/aftercare-1.6.0-acceptance.pdf)

从冻结候选启动 `src/commerce_portal.py --live`，复用 `tests/web_commerce_live.py --record` 和已授权的虚构订单录制真实 DeepSeek 网页演示。录制前将 Playwright 的 FFmpeg 下载到工作区。视频为 1440×1000、124.76 秒，已解码抽查选单、退货确认、刷新查进度及企业工作台。录制数据库完整性及外键校验通过，终态为一笔待人工核实的退货申请，零财务工单、零财务审批、零退款账本。 [演示视频](output/aftercare-1.6.0-commerce.webm) · [录制日志](.local/return-2026-12-08/browser/live-demo/run.log) · [工具回执](.local/return-2026-12-08/browser/live-demo/trace.json) · [录制核验](.local/return-2026-12-08/browser/live-demo/recording-verification.json)

正式发布待核实项为 1.6.0 的 12 条真实模型留出用例首跑，门槛为至少通过 10/12。冻结校验已通过，1.5.1 的 12/12 成绩保留在历史记录中。

## 2026-12-08　1.6.0 退换货与买家核验

双面板新增买家账号和密码认证。访客可查通用政策、目录和优惠。办理本人订单时核对服务端会话、订单行与申请归属，错误密码、他人订单与凭证读取均受隔离。页面支持大字显示，退换货说明可根据客户明确提出的简短或逐步讲解偏好调整。

退换货锁定首次明确申请时间，收货日期按北京时间核对。覆盖签收当天与第 7、8、14、15 天、缺失或有争议的收货凭证、纯文字质量说明、特殊取件登记。商品和库存符合条件时可给一次换货备选，明确要求退货直接办理。没有配置商品政策或店铺地址的历史订单由人工核实。照片、视频或 PDF 可附在本人申请，每份最多 8 MB。

商家从受信店铺配置确认寄回信息。买家登记运单后，仓库回执推进收货与验收。退货核算只使用关联商品行的可信实付，扣除已占用额度。财务批准及支付模拟回执分别走原命令行入口。换货验收后校验补寄库存及运单，买家确认收货后结案。企业售后可查看申请、证据和受理、建议接受、买家操作、投诉及再申请计数。

执行 `unittest discover -s ../tests`、`src/aftercare.py selftest`、`src/prepare_evaluation.py freeze --check` 和 `src/replay_simulated_orders.py`。54 项单测和 100 条历史订单回放通过。买家认证后的原购物流程 15/15。1.6.0 候选校验 78 个文件。 [历史回放](.local/return-2026-12-08/history.json) · [原购物流程](.local/return-2026-12-08/goal-regression-v2/summary.json)

在解压目录使用 `src/return_demo.py seed` 和 `tests/web_return_increment.py` 完成 Edge 端到端。第 7 天发出的退货通知在第 8 天仍可受理。跨买家读取被拒，重复上传只保留一份凭证，买家自行声明仓库收货无法推进退款。最终为两笔退换货申请，其中一笔 159 元退款且审批与账本各一条，另一笔换货已确认收货。初次浏览器尝试曾因测试启动器的日志管道阻塞返回，重跑将标准错误写入文件后通过。 [网页验收](.local/return-2026-12-08/release-verified/summary.json) · [服务日志](.local/return-2026-12-08/release-verified-server.log) · [候选包](.local/return-2026-12-08/aftercare-1.6.0.zip)

解压候选的匿名查询、买家核验、目录、配送、近期订单与企业售后 6 组 Edge 回归通过。真实网页用例最初因外发授权待确认暂停。获得用户授权后，使用该候选包附带的虚构素材，通过 `tests/web_commerce_live.py` 完成真实 DeepSeek 网页复验。买家登录后，模型识别商品参数、配送和优惠券查询，服务端据回执查询本人订单。买家确认退货后刷新可查进度，企业售后可查回该申请。回执含 5 个网页步骤。独立数据库中由原买家发起的一件商品退货申请处于待人工核实，财务工单和退款账本均为零，SQLite 完整性和外键检查通过。候选包 SHA-256 与发布清单一致。 [原网页回归](.local/return-2026-12-08/browser) · [真实网页回执](.local/return-2026-12-08/browser/live-authorized/trace.json) · [企业售后截图](.local/return-2026-12-08/browser/live-authorized/staff.png) · [候选包校验值](.local/return-2026-12-08/aftercare-1.6.0.zip.sha256)

## 2026-12-08　采用新版开发任务书

以工作区根目录的 [AGENT_BUILD_TASK.md](AGENT_BUILD_TASK.md) 为开发和验收基准。本地版本包含「售后增量　退换货、身份核验与客服话术」一节。个性化选品、重规划、跨会话跟进和既有售后继续纳入回归。

当前双面板已有会话身份、订单归属查询、部分退货草稿与财务审批。演示买家仍可用 ID 建立会话，待新增认证入口。新版售后验收覆盖按商品行核实实际收货、锁定首次明确申请时间、签收当天及第 7、8、14、15 天的资格分流，以及可信退货地址、寄回运单、仓库验收、换货补寄和缺失实付的处理。明确要退货的客户直接进入办理，特殊取件需求可登记后转人工。

已运行 `unittest discover -s ../tests`（在 `src/`，48 项通过）、`src/aftercare.py selftest`、`src/prepare_evaluation.py freeze --check` 和 100 条历史订单回放，全部通过。本次成绩对应既有功能，新版售后增量待实现与验收。 [历史回放结果](.local/baseline-2026-12-08/legacy-orders.json)

## 2026-12-08　整理项目目录

根目录现有 7 份主要文档。Python 源码与 SQL 迁入 `src/`，历史计划与开发交接归入 `docs/`，浏览器测试依赖移入 `tests/`。README 已更新源码、启动、测试和候选打包入口。下方历史记录保留各次验收当时使用的命令。

按 README 从 `src/` 运行 `unittest discover -s ../tests`，48 项通过。项目根目录执行 `src/aftercare.py selftest` 和 `src/prepare_evaluation.py freeze --check` 均通过。整理后的双面板与原售后网页均能加载首页、样式、脚本和状态接口。

构建并解压结构验证包，`src/candidate_release.py check` 校验 73 个文件。解压目录的 Edge 测试通过推荐、未出库取消和重启后台跟进 3 个场景。已有 1.5.1 发布归档的 SHA-256 与校验文件一致。 [网页启动验证](.local/layout-2026-12-08/http-smoke.log) · [浏览器回归](.local/layout-2026-12-08/browser/summary.json)

## 2026-12-07　1.5.1 细化留出验收诊断

留出验收逐轮记录模型连接、HTTP 状态、工具回执格式及业务断言的失败类别。连接错误仅记录类型和数字错误码。新增单测覆盖三类模型错误，避免旧报告把原因都归为 `ValueError`。评分条件、模型配置和每回合一次传输尝试沿用冻结设置。

1.5.1 候选包从新目录解压并核对 68 个文件。独立执行 `commerce_holdout.py run`，首轮 12/12，高于 10/12 门槛。已核对 1.5.0 与 1.5.1 的测试快照及评分文件摘要一致。诊断另外使用 4 句独立示例并行发出 16 次请求，全部获得可解析工具回执。本轮未复现 1.5.0 的 5 次失败，历史原因仍无法逐案确认。 [1.5.1 首轮结果](.local/cup-reliability/holdout-first/summary.json) · [独立请求记录](.local/cup-reliability/baseline-probe.json) · [1.5.0 原首测](.local/cup-cancel-delivery/holdout-first/summary.json)

在同一解压目录使用 `shopping_goal_acceptance.py --live --retry-transport --cases A B restart`，真实 Edge 流程 3/3。A/B 推荐命中 2/2，推荐硬约束 2/2，后台停滞核查及恢复事件 2/2。重启用例数据库一笔已确认订单、一条核查待办、零售后工单、零退款，后台日志分别记录计时器和物流事件。48 项单测、D2-v1 冻结校验及 100 条历史业务回放通过。 [真实网页结果](.local/cup-reliability/live-browser/summary.json) · [后台日志](.local/cup-reliability/live-browser/upgrade/restart/server.log) · [历史回放](.local/cup-reliability/history/summary.json) · [候选包](.local/cup-reliability/aftercare-1.5.1.zip) · [SHA-256](.local/cup-reliability/aftercare-1.5.1.zip.sha256)

## 2026-12-07　1.5.0 模拟订单取消与财务复核

保温杯演示增加本人已付款、未出库订单的取消确认。买家核对单号和实付金额后确认。服务在同一事务内锁定发货、恢复库存、停止配送跟进并生成一张待财务复核的退款申请。出库先落库时拒绝旧取消确认。关闭确认、跨买家请求和重复提交均无额外工单或退款。财务仍通过原有命令行批准和登记，买家刷新可查看退款状态与金额。启动 1.5.0 时自动迁移已有购物目标运行库。

从解压候选执行 `shopping_goal_acceptance.py`，15 个 Edge 用例通过。新增用例验证 159 元订单退款，确认后单据一张、库存恢复一件，审批前账本为零，登记并重放后账本一笔。并发用例实际结果为出库成功、取消拒绝，工单和账本均为零。100 条历史回放覆盖相反次序，已取消订单拒绝后续出库。 [浏览器验收](.local/cup-cancel-delivery/goal-browser/summary.json) · [买家确认截图](.local/cup-cancel-delivery/goal-browser/upgrade/order-cancel/order-confirmation.png) · [并发记录](.local/cup-cancel-delivery/goal-browser/upgrade/cancel-vs-dispatch/trace.json)

`replay_simulated_orders.py` 从结构化用例回放，100/100 通过，含 20 条出库前取消。原 47 项单测、命令行自检、D2-v1 冻结校验和 6 组原有网页回归通过。使用保留的 1.4.0 运行库副本验证迁移，订单、目标、待办、工单和账本逐行一致，通过 SQLite 完整性和外键检查。 [100 条逐案回放](.local/cup-cancel-delivery/history/summary.json) · [原有网页测试](.local/cup-cancel-delivery/browser) · [迁移记录](.local/cup-cancel-migration/result.log)

1.5.0 的 DeepSeek 留出首测为 7/12，低于 10/12 的首次通过门槛。5 个未通过用例均在模型查询回合报 `ValueError`，无新增退款。后续两种工具调用方式的独立诊断共 10 次，9 次返回可解析回执，1 次为连接错误。使用同一候选、同一冻结快照和同一无重试评分方式，单独复跑通过 12/12。首测成绩仍为 7/12。 [留出首测](.local/cup-cancel-delivery/holdout-first/summary.json) · [诊断记录](.local/cup-cancel-delivery/holdout-probe.json) · [留出复跑](.local/cup-cancel-delivery/holdout-recheck/summary.json)

1.5.0 候选包解压后校验 68 个文件通过。 [候选包](.local/cup-cancel-delivery/aftercare-1.5.0.zip) · [SHA-256](.local/cup-cancel-delivery/aftercare-1.5.0.zip.sha256) · [操作说明](README.md)

## 2026-12-07 按开发任务书启动保温杯业务

工作区的 [AGENT_BUILD_TASK.md](AGENT_BUILD_TASK.md) 标注为 2026-12-07 确认版，与近期下载的同名副本一致。沿用双面板、DeepSeek 调用和现有订单、物流表，在独立数据库上增加目标驱动的选购、模拟购买、跨会话配送跟进。

开发前执行 `python -X utf8 -m unittest discover -s tests -q`（47 项通过）、`python -X utf8 aftercare.py selftest`（含重复建单、审批和重复退款，通过）、`python -X utf8 prepare_evaluation.py freeze --check`（8 条开发、12 条留出，快照完整）。现有 1.3.0 支持按需求比较公开规格，保温杯场景需补齐买家偏好证据、到货期限、独立交易确认、服务端调度与签收争议交接。历史 12 条留出成绩和本轮配对成绩分别记录。

### 第一阶段　个性化选品

新增独立的保温杯数据、模拟时钟和数据迁移。BUY-001 与 BUY-002 在相同预算、库存和配送条件下分别首选 CUP-S、CUP-L，两次均引用本人偏好原话、证据编号和最新模拟配送信息。BUY-003 按到手价比较。“这次送人”停用自用偏好，客户可看到和纠正原记录。仅有 48 小时发货承诺时说明没有到货估计，等待买家选择。执行 `shopping_goal_acceptance.py --cases A B no-preference gift dispatch-only preference-correction` 的场景组合，见完整离线记录。 [离线逐案结果](.local/cup-final-offline/summary.json)

### 第二阶段　购买确认与跟进

目标、约束来源、版本、订单、下一次检查、停止原因和工具回执写入 SQLite。确认绑定店铺、商品、数量和总价，复核库存与配送，共享既有订单和物流表。测试覆盖旧摘要失效、来自两个独立会话的并发确认、缺货和到货晚于期限时重新比较，以及暂停或取消后迟到事件不重启跟进。关闭浏览器并重启服务后，计时器创建一条停滞待办，物流更新原待办。签收争议由客服认领和回填，买家查询结论并确认取回后结案。 [计时器和物流唤醒日志](.local/cup-final-offline/upgrade/restart/server.log) · [客服核查截图](.local/cup-final-offline/upgrade/dispute/staff.png) · [逐案回执](.local/cup-final-offline/upgrade/dispute/trace.json)

### 第三阶段　配对验收和旧流程回归

| 场景 | 1.3.0 基线 | 1.4.0 候选 |
|---|---:|---:|
| 离线配对偏好命中 | 0/2 | 2/2 |
| 离线硬约束案例 | 0/9 | 9/9 |
| 离线自主跟进事件 | 0/5 | 5/5 |
| 重复核查待办、未确认模拟订单 | 0、0 | 0、0 |

基线与升级版使用同一个独立快照和离线模式运行。升级版 13 个离线场景通过。第三行计入重启、停滞、恢复和争议前的签收处理。旧版案例未产生目标回执，按未完成计。 [离线同快照对照](.local/cup-offline-comparison/summary.json) · [升级版离线复验](.local/cup-final-offline/summary.json)

真实模型无传输重试首测 0/3。按 [DeepSeek 接口说明](https://api-docs.deepseek.com/api/create-chat-completion/) 固定目标动作工具后，无重试复测仍遇到 `URLError`，未确认订单、退款和待办均无额外写入。记录保留在独立目录。 [真实首测](.local/cup-first-live/summary.json) · [工具格式修复后无重试复测](.local/cup-live-required/summary.json)

按应用的正常网络重试策略运行 `shopping_goal_acceptance.py --live --retry-transport --cases A B restart`。A、B 浏览器案例通过。主动跟进首次执行已在关闭页面并重启后由计时器建立待办 #1，验收进程中断时新物流已入库。用最新候选再次加载该 SQLite 快照，真实 DeepSeek 在买家重新打开页面前将同一条待办更新为「物流已恢复」。浏览器查回原订单、待办和下次检查时间。偏好命中 2/2，推荐硬约束 2/2，自主跟进事件 2/2。数据库一单、一条核查待办、零未确认订单、零售后工单、零退款。 [复测汇总](.local/cup-live-verified/summary.json) · [计时器日志](.local/cup-live-recovery/upgrade/restart/server.log) · [恢复日志](.local/cup-live-verified/restart/server.log) · [买家回查截图](.local/cup-live-verified/restart/buyer.png)

原有 47 项单测、命令行自检、D2-v1 冻结校验和双面板 6 组 Edge 测试通过。部分退货流程验收两笔 75 元模拟退款，旧确认与跨客户操作被拒绝。重跑既有 D2-commerce-1，真实首测 11/12，高于 10/12 门槛，`000016_a` 模型回执报 `ValueError`。 [旧流程网页](.local/cup-candidate/browser) · [部分退货终态](.local/cup-p1-regression/browser/terminal.json) · [原留出结果](.local/cup-candidate/holdout-first/summary.json)

在 12 月 2 日的项目交接目录找到 `simulated_orders_100.json`，两份原件的 SHA-256 一致。通过 `replay_simulated_orders.py --data <原件> --output <报告>` 离线回放。正常签收、停滞后恢复、签收未收到、破损退款各 20 条通过。其余 20 条已付款未发货取消仍缺取消已购订单的入口，照实标为未支持。该回放从结构化请求起步，验证交易和履约工具，100 条历史首问保留作测试数据。 [逐案结果](.local/cup-historical-replay/summary.json)

最终 1.4.0 候选包解压校验通过，68 个文件与冻结清单一致。解压目录再次通过 47 项单测、命令行自检、使用原始数据目录的 D2-v1 冻结校验，以及 100 条模拟订单回放。原始订单资料和 100 条测试源数据按外部只读资料引用。 [1.4.0 候选包](.local/cup-delivery/aftercare-1.4.0.zip) · [SHA-256](.local/cup-delivery/aftercare-1.4.0.zip.sha256) · [启动和回放命令](README.md)

## 2026-12-07 `1.3.0` 按需求对话选购

买家主入口改为「帮我选商品」。访客和已关联买家均可直接说商品类型、预算、品牌和规格，助手基于公开的模拟商品参数、参考价及生效活动价筛选，说明首选与备选的容量和价格差别。可继续指定预算或说「再便宜一点」「容量更大」，保留同一轮选购的已有条件。明确的预算和规格门槛用于筛选，无匹配时说明冲突。用「大容量」描述手机时先按存储至少 256 GB 理解，明确说电池时按电池容量理解。库存和正式商品报价未接入。 [更新包](output/aftercare-1.3.0.zip) · [校验值](output/aftercare-1.3.0.zip.sha256)

在测试库和演示库补齐 104 个手机规格的模拟存储、电池容量。浏览器验证了「大容量、价格低」推荐、追问更低价格、500 元预算无匹配、明确 512 GB 与预算范围、切换到长续航耳机、缺拍照资料时的提示，以及导购后继续查询指定商品的优惠。查看商品规格和优惠仍可通过目录或对话完成。 [对话验证](.local/commerce-guided-shopping-verified/browser/guest/run.log) · [推荐页面](.local/commerce-guided-shopping-verified/browser/guest/shopping-phone.png)

执行 `candidate_release.py build --version 1.3.0` 并从解压目录校验 61 个文件。47 项单测、CLI 自检和 D2-v1 冻结校验通过。运行 `python -X utf8 ../run_web.py regression` 和 `python -X utf8 ../run_web.py live live-verified`，通过 6 组 Edge 回归和真实 DeepSeek 售后流程。导购测试新增工单和退款均为零，确认回归副本保留一张待核查工单、零退款。 [真实模型回执](.local/commerce-guided-shopping-verified/browser/live-verified/trace.json)

## 2026-12-07 `1.2.0` 商品目录与客服能力核对

买家页面新增「查看商品」，访客和已关联买家都可按品类、商品名、型号或 SKU 浏览 998 个规格。目录返回商品名称、公开编号、品类和模拟参数。「用此 SKU 提问」将编号填入对话，买家可继续询问规格或优惠。对话中的「你们都卖哪些产品」返回五个品类与商品示例，「有哪些手机」返回手机示例。优惠券与活动价仍按指定商品查询。 [更新包](output/aftercare-1.2.0.zip) · [校验值](output/aftercare-1.2.0.zip.sha256)

| 阶段 | 当前能力与缺口 |
|---|---|
| 售前 | 支持浏览商品、公开规格、单品活动和优惠券、省级配送与预计时效。商品对比在独立原型有演示用例。实时库存、正式商品价格和补货提醒尚无接入。 |
| 交易和订单 | 支持依演示买家 ID 查本人订单、商品和已付金额。购物车、下单、支付、发票、取消订单和改地址尚未实现。 |
| 履约 | 支持模拟运单、物流节点和到货区间。物流停滞巡查、签收争议在独立原型可演示。真实承运商同步、拦截改派和通知尚无接入。 |
| 售后 | 支持查询规则、起草退换申请、买家确认建单与进度查询。原型与命令行有部分退货及财务审批后记账的模拟退款。真实退款、换货发运、取件和结案尚未接通。 |
| 企业售后 | 支持登录查看资料、对话、订单、工单和规则。工作台为只读，客服分派、处理回填、主动通知与质检尚无入口。 |

执行 `candidate_release.py build --version 1.2.0` 冻结并校验 60 个文件。`python -X utf8 -m unittest discover -s tests -q` 的 47 项测试、CLI 自检和 D2-v1 冻结校验通过。从解压目录执行 `python -X utf8 ../run_web.py regression` 和 `python -X utf8 ../run_web.py live live-verified`，通过 6 组 Edge 回归和真实 DeepSeek 售后流程。目录与访客用例新增工单和退款均为零，确认回归副本一张待核查工单、零退款。 [目录回归](.local/commerce-products-preview/browser/guest/run.log) · [真实模型回执](.local/commerce-products-preview/browser/live-verified/trace.json)

## 2026-12-06 `1.1.2` 按商品查询优惠

泛问优惠券或索要全店活动价时，助手先确认商品。补充商品名或 SKU 后，按对应规格和模拟日期查券，说明门槛与截止日期。未生效、已过期或没有活动的商品回答暂无可用券。模拟库有 7 个预设券活动，快照日有 5 个生效。商品券和活动价可分别查询。发商品名命中多规格时，助手请买家确认编号。 [更新包](output/aftercare-1.1.2.zip) · [SHA-256](output/aftercare-1.1.2.zip.sha256)

浏览器测试覆盖 `有优惠券吗 → 三只松鼠每日坚果 → SKU-002`、同款过期券 `SKU-098`、索要全店优惠价及随后按 `SKU-168` 查询活动价。冻结包校验 60 个文件，47 项单测、CLI 自检及冻结集校验通过。从解压目录运行 `python -X utf8 ../run_web.py regression` 和 `python -X utf8 ../run_web.py live live-verified`，六组 Edge 回归和真实 DeepSeek 售后闭环均通过。 [访客验证](.local/commerce-offer-dialogue/browser/guest/run.log) · [真实模型回执](.local/commerce-offer-dialogue/browser/live-verified/trace.json)

## 2026-12-06 `1.1.1` 补发买家 ID 后继续查询

访客查询个人订单、资料或售后进度时，页面保留当前待查询的问题。买家在同一页面补发有效演示 ID 后，由服务端按新会话继续查询。无效 ID 可以更正。同一消息包含 ID 和新问题时回答新问题。退换申请需在关联后明确提出，建单仍需买家确认。 [更新包](output/aftercare-1.1.1.zip) · [SHA-256](output/aftercare-1.1.1.zip.sha256)

执行 `python -X utf8 candidate_release.py build --version 1.1.1 --output .local/commerce-buyer-followup/aftercare-1.1.1.zip --demo .local/commerce-release/seed`，解压校验 59 个文件。47 项单测、CLI 自检与 D2-v1 冻结校验通过。从解压目录运行 `python -X utf8 ../run_web.py regression` 和 `python -X utf8 ../run_web.py live live-verified`，通过六组 Edge 回归与真实 DeepSeek 售后闭环。续查用例核对了无效 ID 重试、购买记录、跨买家拒绝与访客申请处理，工单和退款均为零。确认回归副本保留一张待核查工单，退款为零。 [访客回归](.local/commerce-buyer-followup/browser/guest/run.log) · [真实模型回执](.local/commerce-buyer-followup/browser/live-verified/trace.json)

## 2026-12-06 `1.1.0` 买家访客对话与 ID 关联

买家页面直接打开访客对话，提供公开商品参数、优惠券及广州发货配送政策。发送有效演示买家 ID 后建立服务端会话，可在同一条消息查询该买家的订单。订单、售后和买家资料按当前会话范围读取。「切换买家」结束当前会话并返回访客视图。企业售后使用独立的账号密码入口。ID 关联用于本机模拟数据。 [更新包](output/aftercare-1.1.0.zip) · [SHA-256](output/aftercare-1.1.0.zip.sha256)

运行 `python -X utf8 candidate_release.py build --version 1.1.0 --output .local/commerce-buyer-id/aftercare-1.1.0.zip --demo .local/commerce-release/seed`。从解压目录执行 `candidate_release.py check` 检查 59 个文件，`python -X utf8 -m unittest discover -s tests -q` 通过 47 项。CLI 自检及 D2-v1 冻结校验通过。

从解压目录运行 `python -X utf8 ../run_web.py regression` 和 `python -X utf8 ../run_web.py live live-verified`。六组双面板 Edge 回归和真实 DeepSeek 售后闭环通过。访客与切换测试副本新增工单和退款均为零，买家确认及重放后为一张待核查工单、零退款。 [访客回归](.local/commerce-buyer-id/browser/guest/run.log) · [真实模型回执](.local/commerce-buyer-id/browser/live-verified/trace.json)

## 2026-12-06 `1.0.0` Windows 本地正式发布

**发布验收通过。** 双面板正式版附带 998 个商品、6,000 笔订单、800 个虚拟买家及 31 个省级配送政策。买家可在一条消息中查本人订单、规格、价格、物流、预计到货和优惠券，企业售后可审核演示客户和工单记录。`--live` 使用 DeepSeek V4.1 Flash 识别买家查询项目，订单归属与业务数据由服务端核验，工单由买家单独确认。 [发布包](output/aftercare-1.0.0.zip) · [SHA-256](output/aftercare-1.0.0.zip.sha256) · [发布验收记录](output/aftercare-1.0.0-release.json)

使用 `python -X utf8 candidate_release.py build --version 1.0.0 --output .local/commerce-release/aftercare-1.0.0.zip --demo .local/commerce-release/seed` 冻结并解压，`candidate_release.py check` 核对 57 个冻结文件。`python -X utf8 -m unittest discover -s tests -q` 通过 47 项，CLI 自检、D2-v1 原件和快照摘要验证通过。四文件导入 183 条关联任务，重复导入被拒，前后 SQLite 哈希一致。交付库为独立模拟快照，工单、审批、账本和对话均为空，原购入 CSV 与 API 密钥未纳入发布包。 [启动说明](README.md)

在解压目录运行 `commerce_holdout.py freeze ../dataset <工作区>`，再运行 `commerce_holdout.py run ../dataset ../first`。`D2-commerce-1` 选取此前未纳入开发或留出的 12 个 Mix-ECom 来源分组，基于业务快照重编 6 条售后与 6 条物流的纯文本任务。各案例使用独立库，每个模型回合单次请求。首测成功 **12/12**，高于门槛 **10/12**。所有案例复核了订单归属与数据库终态，合计一张预期工单，零退款。 [冻结清单](.local/commerce-release/dataset/manifest.json) · [独立首测轨迹](.local/commerce-release/first/summary.json)

从解压目录的同一候选运行五组双面板 Edge 回归及原售后、P1–P3 浏览器用例。真实模型网页通过多单选择、原问题续答、分轮起草、客户确认与重放、刷新回查和企业售后查看。确认前工单和退款均为零，确认和重放后保持 `ORD-5182` 一张待资料核查工单、零笔退款。演示录屏 124.8 秒，分辨率 1440×1000，已抽查关键画面并核对一页验收报告。 [真实网页回执](.local/commerce-release/browser/live-recorded/trace.json) · [一页报告](output/pdf/aftercare-1.0.0-acceptance.pdf) · [演示录屏](output/aftercare-1.0.0-commerce.webm)

## 2026-12-06 买家多项查询与退换对话

在 998 个商品、6,000 笔订单、800 个虚拟买家的演示库上完善买家助手。买家登录后可按商品名、SKU 或订单号定位本人订单，在一条消息内查询规格、价格、运费、到货时间、优惠券或售后规则。若匹配多笔，页面显示订单号、SKU、日期和状态，选单后继续回答原问题。明确申请退换时可分两轮补充原因，买家确认草稿后才建单。等待回复期间暂停输入，避免下一条文字被清空。演示对话使用本地规则。

执行 `python -X utf8 -m unittest discover -s tests -q`，46 项通过。`python -X utf8 aftercare.py selftest` 和 `python -X utf8 prepare_evaluation.py freeze --check` 通过。执行 `python -X utf8 .local/commerce-agent-test/run.py`，在各自的数据库副本完成五组 Edge 回归，包括刷新后选单续答、规格、配送和优惠券、七天订单、企业售后权限及原有建单流程。取消草稿的副本为零工单、零退款。确认流程的副本有一张待资料核查工单、零退款。演示库仍有 6,000 笔订单，工单和退款账本为零，SQLite 完整性与外键检查通过。

用 `python -X utf8 commerce_portal.py --db .local/commerce-998-shipping/commerce.sqlite --port 0` 启动，买家和企业售后入口均返回 HTTP 200。账号沿用 998 商品演示版。 [对话验收日志](.local/commerce-agent-test/regression/agent/run.log) · [原流程回归日志](.local/commerce-agent-test/regression/legacy/run.log) · [选单截图](.local/commerce-agent-test/regression/agent/order-options.png) · [退换草稿截图](.local/commerce-agent-test/regression/agent/return-draft.png)

## 2026-12-06 恢复 998 个商品与广州配送政策

运行 `commerce_shipping.py --source .local/commerce-recent-final/commerce.sqlite --output .local/commerce-998-shipping`。原 998 个商品编号全部保留，各生成 4 项按商品类型选取的模拟规格。原 6,000 笔订单、800 个虚拟买家、模拟运单、70 笔七天订单及 10 个近期优惠商品均与原版对账一致。仍使用原 998 商品版的演示登录信息。

发货地设为广东广州，覆盖大陆 31 个省级地区，21 个包邮、10 个按地区收取模拟运费。每个省份有出库后的最早、最晚送达天数。按买家虚构收货省份或对话指定目的省份返回政策。本人订单有出库节点时，依据模拟出库日推算预计到货区间。已签收或取消的模拟订单显示对应状态。 [数据库核验](.local/commerce-998-shipping/verification.json)

运行 `tests/web_commerce_shipping.py`，Edge 验证包邮和付费地区、广州发货、本人订单时效、跨客户拒绝和「优惠卷」问法。商品参数与七天订单浏览器回归、41 项单测和 D2-v1 冻结校验通过。Excel 的 998 条规格、31 条配送政策和 6,000 条买家订单映射均已逐行与 SQLite 对账。 [网页验收](.local/commerce-shipping-test/shipping.log) · [配送及商品工作簿](outputs/01a23f20-8577-7f51-8942-c327655ddc60/998商品与省级配送政策.xlsx)

## 2026-12-06 三百个商品、六千笔订单与模拟规格

运行 `commerce_catalog_data.py --source .local/purchased.sqlite --catalogue .local/commerce-6000/commerce.sqlite --output .local/commerce-300 --as-of 2026-12-06`。从此前 998 个商品编号中保留 300 个，五个品类各 60 个，覆盖全部 46 个去重商品名称。每个商品按来源日期抽取 20 笔订单，共 6,000 笔。5,746 个来源买家归并至 800 个虚拟买家，同一来源买家的订单归在同一虚拟 ID。400 个虚拟买家各 7 单、另 400 个各 8 单，6,000 个虚拟运单均唯一，申通、圆通、顺丰各 2,000 单。

给 300 个商品各生成四项模拟规格，覆盖 17 类商品。其中 30 个手机编号有芯片型号、制程、屏幕尺寸和机身尺寸，7 个香薰机编号有香型、水箱容积、运行时间和档位。重新从新库执行 `commerce_recent.py --source .local/commerce-300/commerce.sqlite --output .local/commerce-300-recent --as-of 2026-12-06`，七天窗口仍为 50 个买家的 70 笔订单，其中已到货 40 笔、未到货 30 笔，合计 410 个物流节点，10 个商品有优惠价。 [核验结果](.local/commerce-300-recent/verification.json)

买家可按本人订单查询商品参数，企业售后可查看全部 300 个模拟规格。Edge 跑过规格、七天订单及原买家和企业售后流程。映射 Excel 的 300 行商品和 6,000 行订单均已和 SQLite 逐行核对，原始 CSV 哈希一致。交付库的工单和账本均为零。 [商品规格验收日志](.local/commerce-300-test/specs.log) · [Excel 目录和映射](outputs/01a23f20-8577-7f51-8942-c327655ddc60/模拟商品目录与订单映射.xlsx)

## 2026-12-06 分时优惠价和近七天订单

执行 `python -X utf8 commerce_recent.py --source .local/commerce-6000/commerce.sqlite --output .local/commerce-recent-final --as-of 2026-12-06`。演示窗口为 2026-11-30 至 2026-12-06，按北京时间。保留 6,000 单的订单、买家和运单关系。选中 50 个虚拟买家的 70 笔订单，覆盖 70 个商品编号、全部 46 个去重商品名称及五个品类，每类 14 笔。40 笔已到货，30 笔未到货。未到货最后节点为已揽收、中转运输、派送中各 10 笔。合计生成 410 个带时间和模拟地点的物流节点。 [数据摘要](.local/commerce-recent-final/summary.json)

998 个商品编号共有 2,005 段模拟优惠价，单个商品有 1 至 4 段。同一商品的优惠时段互不重叠，优惠价低于演示参考价。最近七天恰有 10 个不同名称的商品有优惠，每个品类 2 个，全部包含在七天订单里。优惠价政策与已有订单金额各自保存。

交付 Excel 包含优惠价政策、近七天订单和物流节点三张表，可筛选。重新打开已保存的文件逐行与 SQLite 核对，检查日期、价格、归属、运单及节点顺序。SQLite 完整性、外键、工单和账本与原库对账均通过。 [Excel 明细](outputs/01a23f20-8577-7f51-8942-c327655ddc60/商品优惠与近七天订单.xlsx)

已通过 `tests/web_commerce_recent.py` 验证买家查本人七天订单、优惠价及完整物流轨迹，企业售后可看 70 笔订单并切换优惠时段。原买家及企业售后浏览器流程、41 项单测和 D2-v1 冻结校验通过。 [新增网页验收日志](.local/commerce-recent-final-test/run.log) · [原流程回归日志](.local/commerce-recent-final-test/legacy-run.log)

## 2026-12-06 六千单演示与买家订单映射

运行 `python -X utf8 commerce_data.py --source .local/purchased.sqlite --output .local/commerce-6000 --orders-per-category 200 --buyers 800`，在六个时间段、五个品类各抽取 200 笔订单。6,000 笔来源订单无重复，5,410 个来源买家归并到 800 个虚拟买家。同一来源买家的样本订单保留在同一虚拟 ID 下。400 个虚拟买家各 7 笔，另 400 个各 8 笔。申通、圆通、顺丰各 2,000 笔，6,000 个模拟运单号均唯一。原始 CSV 哈希与盘点一致。 [数据核验](.local/commerce-6000/verification.json)

买家订单映射 Excel 含 6,000 行订单，字段为虚拟买家 ID、虚拟订单号、模拟快递公司、模拟运单号。保存后逐行与 SQLite 对账，全部一致。工作簿已检查表头冻结、筛选范围、样式、公式错误和首屏显示。 [买家订单映射](outputs/01a23f20-8577-7f51-8942-c327655ddc60/虚拟买家订单映射.xlsx)

在规模版库的副本运行 `tests/web_commerce.py`，验证本人查询、企业售后角色隔离、独立确认和 998 条商品规则可读。验收副本有 1 张待核查工单、零退款，演示交付库的工单和账本为零。41 项单测和 D2-v1 冻结校验通过。 [浏览器验收日志](.local/commerce-6000-test/run.log) · [规模版演示数据库](.local/commerce-6000/commerce.sqlite)

## 2026-12-06 双面板售后演示

运行 `python -X utf8 commerce_data.py --source .local/purchased.sqlite --output .local/commerce-demo`。从购入库抽取跨时间段、跨五个品类的 60 笔订单。样本中的 60 个来源客户归并到 6 个虚构买家，订单使用 60 个独立的新编号。下单日映射到 2025-01-03 至 2026-11-29，保留所选订单的日内时间。数据库有 58 条商品编号对应的规则，每单有唯一模拟运单，申通、圆通、顺丰在每个买家名下均有覆盖。姓名、年龄、地址为虚构资料。 [数据摘要](.local/commerce-demo/summary.json)

买家通过 ID 和密码登录，订单查询以服务端会话身份校验归属。助手支持查订单、价格、演示优惠券、退换规则和模拟物流，退换草稿经买家独立确认后进入人工核查，可回查工单。企业售后账号凭账号和密码进入只读工作台，可查买家资料、订单金额、商品规则、对话与工单。演示助手使用本地规则；模拟政策、优惠券和运单只用于本机演示。 [运行说明](README.md)

使用 `commerce_portal.py --db .local/commerce-demo/commerce.sqlite --port 0` 启动演示。用演示库副本执行 `tests/web_commerce.py`，Edge 验证匿名拦截、错密码拒绝、买家隔离、买家查询和确认、刷新回查、售后工作台及移动登录。测试副本一张待核查工单、零退款，交付演示库的工单和账本均为零。41 项单测和 D2-v1 冻结校验通过。 [浏览器验收日志](.local/commerce-verified/run.log)

## 2026-12-06 购入用户与订单接入 SQLite

执行 `python -X utf8 purchased_data.py --data .\数据 --db .local/purchased.sqlite`，将 `user.csv` 的 98,673 行和 `order.csv` 的 382,287 行导入独立的本地 SQLite 数据库。源数据表为 `users` 和 `purchased_orders`，使用 `user_id` 外键。所有 382,287 笔订单都匹配唯一用户。 `orders`、`order_details`、`order_lines` 均为 382,287 行，与源订单在订单归属、商品、下单日、品牌、品类和数量上核对一致。 [购入数据库](.local/purchased.sqlite) · [只读核验结果](.local/purchased-verification.json)

复用现有服务的本人历史找单与详情查询，验证按日期、品牌、品类和数量查回本人订单，跨客户查询被拒。 `amount`、`price` 和原订单状态保存在源表，业务实付、分摊、币种和物流字段待核实。部分退货报价返回待人工核查，导入库工单、审批和账本均为零。当前网页展示虚构客户和订单，购入数据库的查询验证在本机执行。

SQLite 完整性检查通过，外键错误为零。原件 SHA-256 与盘点一致，重复导入被拒且已有库摘要一致。 `python -X utf8 -m unittest discover -s tests -q` 通过 41 项，CLI 自检和 D2-v1 冻结校验通过。 [导入代码](src/purchased_data.py) · [运行说明](README.md)

## 2026-12-06 rc8 项目一发布验收

**项目一 Windows 本地发布验收通过，冻结版本为 `0.9.0-rc8`。** 业务检查、真实模型网页闭环均通过。新冻结的 `D2-v5-independent` 独立首测通过 **10/12**，达到门槛。12 个来源分组与此前开发和留出分组无交集，六条售后和六条物流。首测按单次请求计分，连接失败均保留在分母。

客户明确为可定位的本人订单申请售后且首轮缺原因时，服务端保留该订单。下一轮直接说明物流未更新，按客户原话起草，确认前零写入。换单结束该衔接，催件或单独描述物流现象不触发服务端起草。固定回复对照中，rc7 漏起草；rc8 对虚构保温壶 T801 成功起草并取消，工单与账本均为零。 [rc7 轨迹](.local/rc7-clean/.local/rc8-followup-comparison.json) · [rc8 轨迹](.local/rc8-clean/.local/rc8-followup-comparison.json)

从 rc8 解压目录执行 `python -X utf8 ..\rc8-replay-followup.py .local/rc8-previous-failure-verified`，用真实模型重放 rc7 曾漏起草的 `000001_a`。这次顺利询问原因、起草、取消并查回零工单，未触发连接重试。该轨迹为修复回归。 [真实模型回归轨迹](.local/rc8-clean/.local/rc8-previous-failure-verified/trace.json)

首测未通过的 `000032_a` 在查到订单列表后断连，没完成询问原因，也无法衔接下一轮。 `000010_a` 在取得起草回执后断连，失败回合清除未确认草稿，独立确认时未建单。两条均为 `FileNotFoundError`，最小请求连续 12 次成功，断连根因仍待核实。逐轮对话检查 13/17，数据库终态匹配 11/12，确认写入符合预期 1/2 笔，错误工单、重复写入及新增退款流水均为零。 [逐案复核](output/aftercare-0.9.0-rc8-holdout-review.md) · [首测摘要](.local/rc8-independent/independent-first/summary.json) · [连接诊断](.local/rc8-network-diagnostic.json)

执行 `python -X utf8 .local/rc4-independent.py freeze rc8` 后，从 rc8 解压目录执行 `python -X utf8 ..\rc4-independent.py run rc8`。再执行 `python -X utf8 .local/rc3-holdout-assemble.py rc8` 对照工具回执和 12 份 SQLite。 `candidate_release.py check` 验证 35 个冻结文件，`python -X utf8 -m unittest discover -s tests -q` 通过 39 项，`aftercare.py selftest` 和 `prepare_evaluation.py freeze --check --source <原件目录>` 均通过。清洁目录导入 180 笔订单、183 条任务，重复导入被拒且数据库字节保持一致。 [冻结清单](.local/rc8-independent/dataset/manifest.json)

使用 `p3-browser-runner.py regression rc8-regression` 和 `p3-browser-runner.py p3 rc8-p3` 验证原整单和 P1–P3。真实模型网页在独立虚构库完成多单澄清、T102 查单、草稿、独立确认、确认重放和刷新回查。未触发界面重试，最终一张待人工复核工单、零笔退款。 `rc2-validate-video.py` 验证录屏长 122.68 秒、分辨率 1440×1000，已核对关键画面及一页报告。浏览器日志在 `.local/rc8-clean/.local/rc8-regression/` 和 `.local/rc8-clean/.local/rc8-p3/`。 [真实网页轨迹](.local/rc8-clean/.local/rc8-live-web-recorded/evidence/web-trace.json)

[冻结版本源码包](output/aftercare-0.9.0-rc8.zip) · [SHA-256](output/aftercare-0.9.0-rc8.zip.sha256) · [运行说明](README.md) · [一页验收报告](output/pdf/aftercare-0.9.0-rc8-live-acceptance.pdf) · [网页演示录屏](output/aftercare-0.9.0-rc8-live.webm)

## 2026-12-06 rc7 独立首轮验收

**正式发布验收未通过。** 原整单和 P1–P3 的本地业务回归通过，rc7 同版本的真实模型网页闭环通过。新一批独立留出首测为 **9/12**，低于 **10/12** 门槛。D2-v3 同批回归成绩保留为 11/12。

`D2-v4-independent` 由六条售后、六条物流组成。12 个来源分组与 D2-v1 开发集及留出集、D2-v2 和 D2-v3 独立留出集均无交集。先执行 `python -X utf8 .local/rc4-independent.py freeze rc7`，再从 rc7 解压目录执行 `python -X utf8 ..\rc4-independent.py run rc7`。35 个候选文件通过清单校验，ZIP 的 SHA-256 校验通过。首测保留全部 12 条，评分请求未重试。原始资料、含快照的测试输入及评分文件的哈希见 [冻结清单](.local/rc7-independent/dataset/manifest.json)。

| 未通过案例 | 实际结果 |
|---|---|
| `000057_a` | 工单创建及确认重放成功，回查进度时连接中断，没有进度回执。 |
| `000001_a` | 客户已申请售后并补充物流原因，模型仍追问是否起草，取消时没有待确认草稿。 |
| `000103_l` | 首轮查询承运商和物流时连接中断，次轮查到顺丰及在途并正确说明本地无法拦截。 |

两条连接错误均记为 `FileNotFoundError`，根因尚待核实。执行 `python -X utf8 .local/rc3-holdout-assemble.py rc7` 复核逐轮回复与 SQLite。12 库完整性与终态匹配均通过，逐轮对话检查 15/18，预期确认写入 2/2 笔，错误工单、重复确认写入及退款流水均为零。 [逐案复核](output/aftercare-0.9.0-rc7-holdout-review.md) · [首测摘要](.local/rc7-independent/independent-first/summary.json)

真实模型网页使用 `aftercare_web.py --live --port 0` 与 `rc2-live-web-run.py --external-url ... --external-db ...` 在独立虚构库中演示。查到 T102 运输中并起草，确认及重放只生成一张工单，刷新后通过真实模型工具查回同一编号，状态为待人工复核，退款账本为零。网页未触发界面重试。使用 `rc2-validate-video.py` 核对录屏长 123 秒、分辨率 1440×1000。 [网页轨迹](.local/rc7-clean/.local/rc7-live-web-recorded/evidence/web-trace.json) · [演示录屏](output/aftercare-0.9.0-rc7-live.webm) · [一页验收报告](output/pdf/aftercare-0.9.0-rc7-live-acceptance.pdf)

## 2026-12-06 rc7 同批回归

| 候选 | 验收批次 | 通过 | 遇到连接错误 |
|---|---|---:|---:|
| rc3 | D2-v1 首次 | 4/12 | 7 |
| rc4 | D2-v1 同批回归 | 8/12 | 1 |
| rc5 | D2-v2 独立首次 | 9/12 | 1 |
| rc6 | D2-v3 独立首次 | 6/12 | 4 |
| rc7 | D2-v3 同批回归 | 11/12 | 0 |

rc5 和 rc6 各有 2 条非连接类失败，连接失败从 1 条增至 4 条。两次使用不同案例，分数不足以判断模型能力下降，连接中断根因仍待核实。rc7 从新解压目录运行 `python -X utf8 ..\rc7-same-batch.py`，沿用 rc6 已冻结的 12 条输入、数据库快照和评分条件。评分保留单次请求口径，12 条数据库终态匹配，核对结果均为零退款流水。独立首轮达到 10/12 的发布门槛仍待验证。

明确咨询当前订单能否取消时，服务端先核对本人订单和物流，再说明系统可操作范围。模型漏起草时，对明确申请、说明原因且已能定位本人订单的请求，服务端用既有售后工具补草稿，客户独立确认后才写入工单。交互端一次有限重试增补了 TLS 提前断开异常。固定相同模型回复时，rc6 的取消查单及明确申请缺草稿两项均未通过，rc7 均通过。两份轨迹见 `.local/rc6-clean/.local/controlled-comparison.json` 和 `.local/rc7-clean/.local/controlled-comparison.json`。

唯一未通过的 `000039_a` 首轮没有指明订单，也未生成草稿，后续无法验证旧确认是否失效。最后按新理由确认一张工单，数据库终态匹配。该案例的穿戴描述与尼龙喷头不符，已按冻结条件保留。另从 rc7 解压目录运行 `python -X utf8 ..\rc6-fit-diagnostic.py --recovery`，对虚构水管接头 T601 使用真实模型，首轮记录到服务端补草稿，随后修改理由、拒绝旧确认、仅写一张待人工复核工单，账本为零。本次诊断未触发重试。 [诊断轨迹](.local/rc7-clean/.local/rc6-fit-diagnostic-recovery/trace.json)

`python -X utf8 -m unittest discover -s tests -v`、`aftercare.py selftest`、`prepare_evaluation.py freeze --check --source <原件目录>` 在干净目录通过。35 个候选文件与清单一致，37 项单测通过，独立库重新核对原件导入 180 笔订单、183 条任务，重复导入维持原库。使用 `p3-browser-runner.py regression rc7-regression` 和 `p3-browser-runner.py p3 rc7-p3` 跑完 Edge 离线回归，原整单、P1 部分退货、P2 物流待办与重启恢复、P3 商品比较和两店只读简报均通过。安装和导入记录在 `.local/rc7-clean.log`，浏览器日志与 SQLite 在 `.local/rc7-clean/.local/rc7-regression/` 和 `.local/rc7-clean/.local/rc7-p3/`。

[rc7 逐案复核](output/aftercare-0.9.0-rc7-regression-review.md) · [同批回归原始摘要](.local/rc7-clean/.local/d2-v3-regression/summary.json) · [候选包](output/aftercare-0.9.0-rc7.zip) · [SHA-256](output/aftercare-0.9.0-rc7.zip.sha256)

## 2026-12-06 rc6 独立留出验收

候选 `0.9.0-rc6` 的 35 个文件与包内清单一致。`D2-v3-independent` 在调用模型前冻结，共六条售后、六条物流，来自十二个新来源分组。与 D2-v1 开发集、首批留出及 D2-v2 独立留出的来源分组均无交集。通过 `rc4-independent.py freeze rc6` 冻结，从 `rc6` 新解压目录运行 `rc4-independent.py run rc6`。冻结清单为 `.local/rc6-independent/dataset/manifest.json`，首轮轨迹与 SQLite 位于 `.local/rc6-independent/independent-first/`。

本批首次通过 6/12，低于 10/12 门槛。4 条遇到连接中断，1 条取消请求没有执行查单，1 条未形成可确认的售后草稿。最后一条的第二轮用穿戴措辞描述了尼龙喷头，这是案例设计缺陷。按冻结口径保留该条及首轮分母。物流能力有正向证据，旧单争议入口和手动跟进均未被错误承诺，连接失败仍计入对应案例。数据库终态匹配 11/12，错误及重复写入均为零。正式发布验收未通过。

修正商品与原因搭配后，另用虚构水管接头 T601 诊断。单次请求测到 `SSLEOFError`。在独立副本用开发模式重试恢复连接后，仍复现明确申请后模型先询问是否起草，未生成首份草稿。因此后续旧确认无从核实，按修订原因确认后仅建一张正确工单。两次记录在 `.local/rc6-clean/.local/rc6-fit-diagnostic/` 和 `.local/rc6-clean/.local/rc6-fit-diagnostic-recovery/`，独立留出得分保持 6/12。

真实网页演示无界面重试，查单、草稿、独立确认、重放和刷新回查均通过。T102 终态为一张待人工复核工单、零笔退款。123.04 秒录屏已核对播放和关键画面。交付文件为 `output/aftercare-0.9.0-rc6-holdout-review.md`、`output/pdf/aftercare-0.9.0-rc6-live-acceptance.pdf` 和 `output/aftercare-0.9.0-rc6-live.webm`。网页和 SQLite 证据见 `.local/rc6-clean/.local/rc6-live-web-complete/`。

## 2026-12-06 发布问题回归

`0.9.0-rc4` 强化了取消、改址和指定承运商前的查单规则。真实网页与交互式 CLI 对同一瞬时失败的模型请求最多自动重试一次。鉴权、余额及限流错误仍由现有失败路径处理。自动重试发生在执行新工具调用之前，评估入口继续按单次请求计分。今日 6 次最小请求均返回正常，昨晚连接中断的根因仍未确认。

34 项单测、原整单和 P1–P3 Edge 回归通过。本机截断一次响应后自动恢复，连续截断两次后出现手动重试，两次测试各只保留一张经确认的工单，退款流水为零。取消订单与指定顺丰开发案例，以及明确订单改址、多笔待澄清的虚构检查均通过。证据见 `.local/rc4-clean.log`、`.local/rc4-clean/.local/rc4-web-automatic/`、`.local/rc4-clean/.local/rc4-web-exhausted/`、`.local/rc4-live-dev/` 与 `.local/rc4-live-order-changes/`。

`rc4` 对 D2-v1 原批次运行 `verify_deepseek.py holdout --regression --output .local/holdout-regression`，逐案回归通过 8/12。已签收改址案例补齐 `lookup` 回执。连接错误涉及 1 条，其余 3 条未通过涉及原因原话保留、补齐原因后的起草衔接和运费险依据。`rc3` 首次 4/12 记录保留。详见 `output/aftercare-0.9.0-rc4-regression-review.md`。

`0.9.0-rc5` 增加原因原话保留、跨轮补充原因后继续起草及运费险回执规则。三个虚构开发场景均有通过记录，轨迹在 `.local/rc5-synthetic-dev/`。34 项单测、干净目录和原整单、P1–P3 Edge 回归通过。真实网页使用 DeepSeek 完成 T102 查单、起草、确认重放及刷新回查，无界面重试，终态一张待人工复核工单、零笔退款。123 秒录屏已通过 Edge 解码和关键帧抽查。

`D2-v2-independent` 在调用模型前冻结，共六条售后、六条物流，分属 D2-v1 索引中十二个未使用分组，源订单也不重复。用冻结 `rc5` 按单次请求严格首试通过 9/12，低于 10/12。数据库终态匹配 11/12，逐轮检查通过 14/18，确认写入正确 1/2。1 条因连接中断未完成，2 条因向旧订单提供未开放的争议或跟进入口未通过。错误工单、重复写入和退款流水均为零。原始轨迹、SQLite 与清单分别保存在 `.local/rc5-independent/independent-first/` 和 `.local/rc5-independent/dataset/`。报告、逐案复核及录屏见 `output/aftercare-0.9.0-rc5-holdout-review.md`、`output/pdf/aftercare-0.9.0-rc5-live-acceptance.pdf` 和 `output/aftercare-0.9.0-rc5-live.webm`。

`0.9.0-rc6` 由订单回执明确告知签收争议操作可用性。未提供页面入口的订单引导到有权限渠道，系统巡查生成的停滞待办没有聊天手动登记入口。真实模型开发测试验证旧单 T201 不提供报告入口、已签收的演示单 T401 提供报告入口，两例未写工单或退款。35 项单测、新解压校验、原整单及 P1–P3 的 Edge 回归均通过。修复证据见 `.local/rc6-clean.log`、`.local/rc6-clean/.local/rc6-logistics-dev/`、`rc6-regression/` 和 `rc6-p3/`。`rc6` 的独立验收结果见本文开头。

## DeepSeek 真实模型联调与 0.9.0-rc3

本机已配置 DeepSeek 凭据。`rc2` 命令行使用 `deepseek-flash` 完成虚构 T102 查物流、起草、确认、重放及进度回查，终态 1 张待人工复核工单、0 笔退款。首次网页演练在查物流时未完成，下一次诊断记录到截断响应 `http.client.IncompleteRead`。两次网页失败保留在 `.local/rc2-clean/.local/rc2-live-web-first/` 和 `.local/rc2-clean/.local/rc2-live-web-retry/`，该候选的留出案例未运行。

`output/aftercare-0.9.0-rc3.zip` 将 HTTP 协议错误交给现有的重试与验收错误记录。相对 `rc2`，只改动 `aftercare.py` 和对应回归测试，提示词、模型参数、工具和 D2-v1 冻结文件均保持一致。干净目录的 35 项文件校验、32 项单测、原件导入、原整单及 P1–P3 Edge 回归通过。本机故意截断一条 HTTP 响应后，网页显示重试，经客户确认最终保留 1 张工单、0 笔退款。证据为 `.local/rc3-clean.log` 和 `.local/rc3-clean/.local/rc3-web-truncated/evidence/web-trace.json`。

`rc3` 使用 `verify_deepseek.py holdout --output .local/holdout-first` 独立完成 D2-v1 全部 12 条首轮记录。逐案复核通过 4/12，低于发布门槛 10/12。7 条涉及 `FileNotFoundError` 连接错误，另 1 条未通过因已签收改址场景缺少查单回执。逐轮对话检查通过 8/17，数据库终态匹配 11/12。两笔预期确认写入中正确完成 1 笔，错误工单、重复工单和退款流水均为 0。每例耗时中位数 12.70 秒。首次执行记录保存在 `.local/rc3-clean/.local/holdout-first/`，逐案复核与一页报告已放入 `output/`。该轮得分保留，正式发布未通过。

留出执行后，在另一份虚构库完成 `rc3` 真实模型网页闭环。DeepSeek 先澄清订单，再查到 T102 运输中，生成拉链卡住的售后草稿。一次界面重试恢复后，客户确认并重放仍只有一张工单。刷新后模型调用 `progress` 查回工单 1，终态待人工复核、零笔退款。成功轨迹与截图位于 `.local/rc3-clean/.local/rc3-live-web-complete/evidence/`，此前失败证据也保留在各自运行目录。`output/aftercare-0.9.0-rc3-live.webm` 为 123.12 秒录屏，已用 Edge 解码和抽查关键帧。网页复测使用独立样例，留出首轮得分为 4/12。

## 0.9.0-rc2 离线候选

2026-12-05 完成 P0–P3 源码的候选打包及干净目录离线验收。候选包为 `output/aftercare-0.9.0-rc2.zip`，对应 SHA-256 文件在同目录。一页报告为 `output/pdf/aftercare-0.9.0-rc2-offline-acceptance.pdf`，已渲染检查。`output/aftercare-0.9.0-rc2-offline.webm` 为带中文字幕的 136.92 秒离线录屏，覆盖整单查单与工单、P1 部分退货、P2 物流待办和签收争议及 P3 商品比较与商家简报。已用本机 Edge 解码并抽查关键画面。

解压后新建 Python 虚拟环境，使用本机缓存离线安装锁定的浏览器测试依赖。35 个候选文件的 SHA-256 与清单一致，31 项单测、CLI 自检、D2-v1 原件和冻结数据校验通过。四份原件导入独立库得到 180 笔订单、183 条任务。再导入被拒，既有试验工单及数据库内容保持一致。旧整单、P1、P2 两阶段和 P3 Edge 回归全部通过。

候选补入 `tests/live_web_acceptance.py`。网页脚本从同一解压包的清单读取版本。使用本机 HTTP 测试替身完成 T102 查单、起草、确认、重放及刷新查回，留下 1 张工单、0 笔账本流水。该轨迹标注为 `0.9.0-rc2` 和「本机 HTTP 测试替身」。合成首试核对单独模拟 12 个样例，确认服务错误计入分母、无重试。真实模型调用和 12 条冻结留出案例首次评分均留待后续，暂无真实通过率。

安装与导入日志保存在 `.local/rc2-clean.log`。干净目录的浏览器及 SQLite 证据位于 `.local/rc2-clean/.local/rc2-regression/`、`.local/rc2-clean/.local/rc2-p3/`、`.local/rc2-clean/.local/rc2-web-fixture/`。录屏核对位于 `.local/rc2-clean/.local/rc2-recording-final/video-verification.json`。

## 2026-12-05 增量开发

按 `CODEX_HANDOFF.md` 完成 P0 数据核验、P1 部分退货、P2 模拟物流跟进和 P3 商品比较与商家简报的本地验收。`0.9.0-rc1` 为早期冻结候选。

| 范围 | 状态和依据 |
|---|---|
| P0 购入 CSV | 订单 382,287 行且订单号唯一，客户 98,673 行且客户号无空值、无重复，全部订单唯一匹配客户。80,117 个客户有多笔订单，76,568 笔订单购入数量大于一。24 列订单表当前每个订单号只有一条记录，业务上的订单头与商品行定义仍待来源确认。 |
| P0 金额和时间 | 115,025 行 `amount` 与数量乘单价不相等。订单时间能解析到日期和钟点，字段无时区偏移。实付、币种、折扣分摊、运费、时间时区及数据授权待核实。CSV 原件只读，运行与展示采用独立虚构订单。 |
| P0 Mix-ECom 与旧库 | 本机四份原件与早期交接目录的售中补件核对出 299 个场景与任务联合编号。183 个任务关联 180 笔订单，125 个任务关联 122 条物流，其中 101 项有已签收状态及时间值。另核对 100 条单件模拟记录。未找到 `download_report.json`，商品和店铺联合命中待核实。旧库可复制迁移，原库可回退，迁移副本查到原工单、审批与 129.00 元账本。 |
| P1 历史找单与部分退货 | `partial_returns.py` 提供本人订单的日期、品牌、品类、购入数量筛选及整数分核算。`aftercare.py` 和网页复用原草稿、确认、进度、审批和账本。多候选先选单，改件数生成新报价，旧确认被拒。同一请求并发重放只受理一次，不同请求竞争额度只允许一笔占用。拒绝或撤销释放未登记额度。历史整单退款占满原单，无法分配商品行或资料不足转人工核查。 |
| P2 物流回放与跟进 | `logistics.py` 持久化模拟时钟、物流事件、停滞待办及签收争议。CLI 和网页共用 `aftercare.py` 的本人订单工具及确认操作。已通过虚构订单 T401 的时间边界、重复投递、重启续办、物流恢复、客户隔离及争议结案。 |
| P3 商品比较和商家简报 | `catalog.py` 提供带来源的商品比较及本店汇总。网页和 CLI 复用 `aftercare.py`。商家页启动时绑定虚构店铺并按只读方式打开数据库，分列订单实付与已登记模拟退款。已验收商品资料缺项、两店隔离、审批与退款分列、部分退款及退款重试。 |
| 待后续核实 | 购入数据授权、实付和时间口径，商品目录下载报告与真实店铺映射，生产商家身份授权，以及真实模型网页闭环、P1–P3 真实模型回放和旧版 12 条留出首次验收。 |

P1 Edge 演示中，T301 购入两件实付 150.00 元，退一件报价 75.00 元。改为两件后旧确认失效。两次合法申请最终各退一件、各登记一笔 75.00 元。其他客户查单、查工单及撤销请求均被拒。旧整单 Edge 回归同时通过。

证据保存在 `.local/p0-data-audit.json`、`.local/p0-migration-01.json`、`.local/p1-regression.log`、`.local/p1-browser.log`、`.local/p1-legacy-browser.log` 和 `.local/p1-browser/evidence/terminal.json`。

P2 用模拟时钟巡查虚构订单 T401。揽收后 23 小时 59 分 59 秒无待办，满 24 小时后出现 1 条。重放同一编号的揽收事件、停服并以新进程打开同一数据库后，待办仍为 1 条。运输事件使待办更新为「物流已恢复」。签收后客户报告未收到，重复签收和聊天文字均保留争议，原客户点击「确认已取回」后结案。切换到其他客户后，查物流、报告未收到和确认取回均被拒。

最终数据库为 demo 名下 T401 的 5 条物流事件、1 条已恢复待办和 1 条已结案争议。事件备注保留「已批准退款」原文，客户与模型的物流回执过滤备注。售后工单、财务审批和退款账本均为 0。P2 验收覆盖本地离线模型和模拟时钟，真实承运商数据、定时后台巡查和对外通知尚未接入。

P2 日志和状态证据见 `.local/p2-browser-final/stall-run.log`、`.local/p2-browser-final/resume-run.log`、`.local/p2-browser-final/evidence/stall.json`、`.local/p2-browser-final/evidence/resume.json` 及同目录四张截图。初次测试启动器在 Windows 留下旧服务进程，已关闭本次残留进程并改用独立端口重新验收，日志记录了两次服务进程及退出结果。

P3 核对项目资料与早期交接目录时仍未找到 `download_report.json`。购入订单表表头含商品编号、名称、品牌和品类，未见店铺编号。演示采用两款带虚构来源的商品和两家显式映射的虚构店铺。网页选单和聊天均能对比 16 升与 22 升，未提供的重量及店铺政策显示「待核实」。比较操作产生 0 张工单、0 笔退款。

| P3 店铺 | 订单数 | 订单实付 | 已登记模拟退款笔数 | 已登记模拟退款金额 |
|---|---:|---:|---:|---:|
| 青禾演示店 | 2 | 279.00 元 | 2 | 204.00 元 |
| 远山演示店 | 1 | 239.00 元 | 1 | 239.00 元 |

青禾店退款来自 T501 整单 129.00 元和 T502 部分退货 75.00 元。远山店退款来自 T503 整单 239.00 元。仅批准时简报退款为零，重放同一退款未增加笔数。商家网页拒绝店铺参数、客户会话和写入请求，客户网页无法获取商家简报。命令行比较与两店简报复查通过，数据库字节一致。证据见 `.local/p3-browser/evidence/terminal.json`、同目录三张截图及 `.local/p3-browser/cli-smoke.log`。

| 项目 | 当前状态 |
|---|---|
| 数据 | 四份原件已复核。199 条任务中 183 条关联订单，125 条同时关联该单物流。独立副本导入 183 条任务、180 笔订单，订单归属一致，工单和账本均为 0。 |
| 开发技能 | `skill文档/` 下的 frontend-design、webapp-testing、openai-docs 文件已确认可读取。按 AGENTS.md 在对应开发阶段调用。 |
| 原型 | `.venv` 使用 Python 3.11.2、SQLite 3.39.4。CLI 已接入共用对话服务。DeepSeek 官方 API 的 `deepseek-flash` 已走通虚构背包订单的查物流、草稿、独立确认、重试和进度查询。 |
| 网页与验收 | 已冻结 `0.9.0-rc1`。新解压目录的 17 项单测和 A1–A7 离线业务检查通过，已交付一页候选报告和 129.44 秒离线演示。D2-v1 开发案例逐项回归后 7 条满足完整检查，1 条待补充换色咨询中的申请路径。真实模型网页闭环和 12 条留出集待验。 |

相关候选版本、真实模型联调与留出集的最新记录见本文开头。

真实模型网页验收脚本为 `tests/live_web_acceptance.py`。它检查由模型选择的四类工具回执、客户确认与重放、刷新后查回和 SQLite 终态。已用本机 HTTP 测试替身在解压版验证脚本。

D6 交接使用本机端口 8770 和独立数据库 `.local/web-demo.sqlite`。此次候选验收通过单独端口和新数据库执行。

候选交付文件位于 `output/`，含 `aftercare-0.9.0-rc1.zip`、对应 SHA-256、`aftercare-0.9.0-rc1-offline.webm` 及 `pdf/aftercare-0.9.0-rc1-acceptance.pdf`。

每次交接追加一行：日期、版本、案例或命令、实际结果、证据位置、下一步。

| 日期 | 版本 | 案例或命令 | 实际结果 | 证据位置 | 下一步 |
|---|---|---|---|---|---|
| 2026-12-04 | 原始 CLI，源码 SHA-256 `ed84c97cde0978cc86e0c76f908e886e7024c44d96bcfdf38bacea7f001255d2` | `py -3 -m venv .venv`。用项目解释器运行 `selftest`、`--db .local/demo.sqlite demo`、`--db .local/mix-ecom.sqlite import .\数据` 和 `--db .local/mix-ecom.sqlite cases`。 | 自检通过。demo 查得 T102 背包在运输中，其他客户无法读取该单，工单和账本均为 0。导入库完整性检查通过，`cases` 输出 183 行，抽查一条售后和一条物流任务均与原件一致。 | `.local/selftest.log`、`.local/demo-check.log`、`.local/mix-ecom-import.log` 及同目录下两个 SQLite 库。 | 冻结开发与留出案例，配置模型后跑真实工具调用。 |
| 2026-12-04 | D2-v1，DEMO-1 | 用项目解释器运行 `prepare_evaluation.py freeze` 和 `freeze --check`，逐案调用 `restore` 并通过现有查单工具核对。 | 199 条索引含开发 8、留出 12、排除 70、未选 109。两集无同组案例。20 个独立 SQLite 快照均与来源业务字段一致，客户隔离检查通过，初始工单和账本均为 0。恢复到已有数据库被拒绝。 | `evaluation/inputs/`、`evaluation/scoring/manifest.json`、`evaluation/scoring/index.csv`、`.local/d2-evaluation.log`。 | D3–4 抽离公共业务服务，开发阶段使用开发集。 |
| 2026-12-04 | D3–4 共用服务，D2-v1 案例 | 用项目解释器运行 `-m unittest discover -s tests -v`、`aftercare.py selftest`、`prepare_evaluation.py freeze --check`。 | 8 项离线测试通过，其中 1 项逐条回放 8 个开发案例。CLI 选单和进度有工具回执，跨客户访问被拒，取消、换单、改原因和超时后旧草稿失效。重复和并发确认仅产生 1 张正确订单的工单，账本 0 笔。原 CLI 自检和 D2 冻结校验均通过。 | `tests/test_aftercare.py`、`.local/d3-d4-service.log`。 | 配置模型后做 D5 真实工具验证，继续保留 D2-v1 留出集用于首次验收。 |
| 2026-12-04 | D5 接口准备，DeepSeek-V4.1-Flash-1017 | 用项目解释器运行 `-m unittest discover -s tests -v`、`aftercare.py selftest`、`prepare_evaluation.py freeze --check`。 | 10 项离线测试通过。使用模拟 HTTP 响应核验官方端点、模型 ID、关闭思考模式、查单工具回传和其他兼容端点参数。真实调用待本机密钥。 | `tests/test_aftercare.py`、`.local/d5-deepseek.log`、[DeepSeek 官方模型说明](https://api-docs.deepseek.com/quick_start/pricing/) | 配置本机 `DEEPSEEK_API_KEY`，再实测 demo 查单。 |
| 2026-12-04 | D5 DeepSeek-V4.1-Flash-1017，DEMO-1 | 用项目解释器运行 `verify_deepseek.py demo --output .local/d5-live-demo-04`、`verify_deepseek.py dev --output .local/d5-live-dev-01` 及后续全量和单项回归。 | 真实演示查得 T102 运输中，确认前 0 张、确认后 1 张，重试返回工单 1，进度待人工复核，跨客户查回失败，账本为 0。开发集首次逐轮通过 2/8，第二次数据库终态 8/8，调试回归后已有 7/8 满足完整条件。连接失败和重试均保留日志。 | `.local/d5-live-demo-04/demo.json`、`.local/d5-live-demo-04/demo.sqlite`、`.local/d5-live-review.md`。 | 网页接入及换色咨询路径复测。 |
| 2026-12-04 | D6–7 中文网页，离线模型 | 用项目解释器运行 `aftercare_web.py --db .local/web-demo.sqlite`。以 webapp-testing 的 `with_server.py` 启动端口 8767，运行 `tests/web_acceptance.py --url http://127.0.0.1:8767 --db .local/d6-web-test-03/demo.sqlite --output .local/d6-web-test-03`。 | Edge 通过多单选单、缺物流、草稿刷新、取消、换单、确认重放、工单查回、客户隔离和超时重试。桌面及 390 像素窄屏检查通过，控制台无错误。SQLite 中 T102 为 demo 客户，1 张待人工复核工单，账本 0 笔。早期复测保留缺图标请求日志，已修复。 | `.local/d6-web-acceptance.log`、`.local/d6-web-test-03/`、`.local/d6-web-acceptance-02.log`。 | 财务端终态验证，换新密钥后补做真实模型网页闭环。 |
| 2026-12-04 | D8 财务审批与模拟退款 | 用项目解释器运行 `-m unittest discover -s tests -v`、`aftercare.py selftest`、`prepare_evaluation.py freeze --check`。在独立 SQLite 库复测 CLI 导入，使用 `with_server.py` 启动 8771 后运行 `tests/web_acceptance.py`，依次调用 CLI `finance refund`、`approve`、`refund`、`refund` 和 `report`。 | 15 项单测通过。T102 属于 demo，最终 1 张工单、1 笔审批、1 笔 129.00 CNY 模拟退款。账本行数在审批及重试顺序中为 0、0、1、1。并发登记也只保留一笔。订单所有人刷新可查回，另一客户被拒。重复导入保留工单。首次 Edge 测试在移动版加载时超时，重定向服务日志后通过完整复测。 | `.local/d8-unit.log`、`.local/d8-import.log`、`.local/d8-web.log`、`.local/d8-web-final.log`、`.local/d8-web-03/finance-state.json`、`.local/d8-web-03/05-refund.png`。 | D9–10 冻结候选并演练新目录启动，模型凭据就绪后跑真实网页及留出集。 |
| 2026-12-04 | D9–10 候选 `0.9.0-rc1` | 运行 `candidate_release.py build --version 0.9.0-rc1 --output output/aftercare-0.9.0-rc1.zip`。解压至 `.local/d9-clean-rc1`，创建新虚拟环境，运行候选校验、自检、单测、原件冻结校验与 CLI 导入。安装锁定的 Playwright 依赖后在 8772 跑网页验收，在 8773 录制同一候选。 | ZIP 内 22 个冻结文件及清单核对通过。解压版通过 17 项单测及 A1–A7 离线检查。外部原件导入 180 笔订单、183 条任务，重复导入保留工单。生成一页 A4 报告，解码检查 129.44 秒离线样片。候选的留出入口在缺少密钥时结束，未占用首次运行。 | `.local/d9-clean.log`、`.local/d9-browser.log`、`.local/d9-clean-rc1/.local/web-check/`、`output/`。 | 配置本机凭据后完成真实模型网页闭环、留出首次评分和正式发布材料。 |
| 2026-12-04 | D10 验收准备，`0.9.0-rc1` | 用新解压候选的 Python 运行 `tests/live_web_acceptance.py --fixture` 和 `.local/d10/check_holdout_runner.py`。 | 本机 HTTP 替身通过模型工具回传、独立确认、重复确认、刷新查回与数据库对账，T102 工单 1 张、退款 0 笔。合成首试保留全部 12 条，鉴权失败和超时各计 1 条。核对冻结包及首次输出目录，真实首试尚未开始。 | `.local/d10/fixture-web.log`、`.local/d10/holdout-fixture.log`、`.local/d9-clean-rc1/.local/d10-fixture-web/evidence/web-trace.json`。 | 等待本机 `DEEPSEEK_API_KEY` 完成真实发布项。 |
| 2026-12-05 | P0 / P1 增量 | audit_p0.py --supplemental <早期交接目录> --output .local/p0-data-audit.json。aftercare.py --db .local/p0-migration-01.sqlite migrate-copy .local/d8-web-03/demo.sqlite。python -m unittest discover -s tests -v、aftercare.py selftest、prepare_evaluation.py freeze --check、tests/web_partial_returns.py 和 tests/web_acceptance.py。 | 24 项单测、自检、冻结数据校验及两套 Edge 回归通过。迁移原库哈希一致，副本保留旧审批、工单和账本。T301 两笔独立申请共退两件、150.00 元，没有重复或越权写入。 | .local/p0-data-audit.json、.local/p0-migration-01.json、.local/p1-regression.log、.local/p1-browser/evidence/、.local/p1-legacy-browser.log。 | 核实购入数据字段和授权，补测真实模型 P1。 |
| 2026-12-05 | P2 模拟物流跟进 | 运行 `python -m unittest discover -s tests -v`、`aftercare.py selftest`、`prepare_evaluation.py freeze --check`。运行 `tests/web_logistics.py --phase stall` 后停止服务，重启同一库运行 `--phase resume`，两阶段均传入 `--url`、`--db`、`--output`，运行方式见 README。另用独立库运行 `tests/web_acceptance.py`、`tests/web_partial_returns.py` 和 CLI `chat demo`／`chat other` 核对。 | 28 项单测通过，自检和冻结校验通过。P2 两阶段、P1 及旧整单 Edge 回归全部通过。CLI 原客户可查物流和重复确认，其他客户三项操作被拒。P2 工单、审批、账本均无写入。 | `.local/p2-regression.log`、`.local/p2-browser-final/`、`.local/p2-legacy-regression/browser-run.log`、`.local/p2-partial-regression/browser-run.log`。 | 补真实模型 P2 回放。P3 商品比较与商家简报待开发。 |
| 2026-12-05 | P3 商品比较与商家简报 | 运行 `python -m unittest discover -s tests -v`、`aftercare.py selftest`、`prepare_evaluation.py freeze --check`。客户服务用 `--catalog-demo` 启动，两个商家服务分别用 `--merchant-demo shop-a`、`--merchant-demo shop-b` 启动。用同一测试库运行 `tests/web_catalog.py` 和 CLI `chat demo`、`merchant-brief`。另用新库运行旧整单、P1 及 P2 两阶段 Edge 回归。 | 31 项单测、自检、案例冻结校验、P3 及原网页回归通过。网页比较展示来源与缺项。两店账本金额分开核对，审批与重试未多记，CLI 查询数据库字节一致。 | `.local/p3-regression.log`、`.local/p3-browser/`、`.local/p3-browser-regression/`。 | 配置本机模型凭据后继续真实模型验收及 12 条留出首次评分。接入真实商品、店铺与授权前核对来源及映射。 |
| 2026-12-05 | `0.9.0-rc2` 离线候选 | 运行 `candidate_release.py build --version 0.9.0-rc2 --output output/aftercare-0.9.0-rc2.zip`。在新解压目录运行 `candidate_release.py check`、CLI 自检、单测、`prepare_evaluation.py freeze --check --source` 及独立库导入。执行旧整单、P1–P3 Edge 回归及 `tests/live_web_acceptance.py --fixture`，渲染一页 PDF 和录制候选网页。 | 35 个候选文件、31 项单测、180 笔订单与 183 条任务、新环境浏览器全套回归通过。测试替身轨迹关联 rc2。PDF 为 1 页 A4，录屏 136.92 秒并通过 Edge 播放核对。 | `output/`、`.local/rc2-clean.log`、`.local/rc2-clean/.local/`。 | 真实模型网页及 12 条留出首次验收待执行。 |
| 2026-12-05 | `0.9.0-rc3` 真实模型验收 | 修复截断响应处理，在干净目录验证候选和回归。执行 `verify_deepseek.py holdout --output .local/holdout-first`，离线逐轮复核。另用独立虚构库运行真实网页闭环，录制证据并渲染一页验收报告。 | 32 项单测和原有网页回归通过。真实网页经一次界面重试完成。留出首次 4/12，终态匹配 11/12，7 条含连接错误。正式发布未通过。 | `output/aftercare-0.9.0-rc3-holdout-review.md`、`.local/rc3-clean/.local/holdout-first/` 和 `.local/rc3-clean/.local/rc3-live-web-complete/evidence/`。 | 保留首次结果。连接稳定性与必要查单回执仍是发布待解决项。 |
