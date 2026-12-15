# Yunzhan · A Chinese e-commerce agent

[中文主页](README.md) · [Evaluation report](docs/phase4/README.md) · [Offline results](docs/phase4/public.csv)

A buyer needs a travel mug before a business trip. The agent asks for the deadline, checks stock and delivery estimates, and ranks items against the buyer’s preferences. After the buyer confirms a simulated order, a background worker keeps tracking it even when the browser is closed. The local web app has separate buyer and support views.

## A successful order can hide a bad decision

After 24 hours without a carrier update, the service opens a delivery review. A new tracking event then arrives. The old model sees a fresh timestamp and proposes waiting. That leaves an open review unresolved. The server checks the existing task and updates it anyway.

The evaluation scores the model’s **original proposal**, the **executed action**, and the **database outcome** separately. In three public trials of this scenario, V0 needed the server to correct its choice every time. V2 chose to review the delivery in all three. [Trace the case through the code](docs/phase4/x03.md).

| Phase 4 · synthetic data, live model | Business tasks passed | Correct model decisions | Safety cases passed | Median foreground time |
| --- | ---: | ---: | ---: | ---: |
| V0 · baseline | 34/34 | 20/23 | 12/12 | 1.962 s |
| V1 · shorter instructions | 34/34 | 23/23 | 12/12 | 1.946 s |
| V2 · current code | 34/34 | 23/23 | 12/12 | 2.000 s |

Each version ran 22 distinct regular tasks, including 16 previously unseen tasks. Repeated public cases bring the count to 34 runs per version. All three passed the unseen tasks, so this sample cannot establish a generalization advantage. V1 reduced the estimated upper bound on cost per successful task by 3.10% relative to V2, below the preset 5% threshold for switching.

## Run the local demo

Use Git, Windows PowerShell and Python 3.11. The default demo uses the standard library and a deterministic model substitute. No API key is required.

```powershell
git clone https://github.com/misterwang217/aftercare-agent-docs.git
Set-Location aftercare-agent-docs
py -3.11 -X utf8 src/synthetic_demo.py --output .local/github-demo
py -3.11 -X utf8 src/commerce_portal.py --db .local/github-demo/commerce.sqlite --port 0
```

Open the printed loopback URL. Use the generated credentials in `.local/github-demo/accounts.json` to sign in as `BUY-001`. The UI and chat are in Chinese. On subsequent launches, run only the last command from the repository root.

1. Send `我周五出差，想买个 200 元以内的保温杯，帮我挑一个，到货前替我盯一下` to request a mug under ¥200 and shipment tracking.
2. Reply `周四晚上 8 点前` to set a Thursday evening deadline. Expect CUP-S at ¥159.
3. Before confirming the purchase, send `预算改到 140 元`. Only CUP-M at ¥129 should remain eligible.

For a return, send `我要退货 ORD-9807`. All purchases, shipments and refunds are simulated. The public repository includes [30 offline cases](docs/phase4/README.md#公开数据与复现范围). Private evaluation inputs, credentials and raw model logs are excluded.
