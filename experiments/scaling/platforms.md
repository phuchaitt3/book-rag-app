# Managed platforms: what adds a copy (step G of #512)

Read on 2026-12-25 from each platform's own documentation; no account was used and nothing was tried. Input for the decision record.

| Platform | Signals for a web copy | How fast it looks | Own signal or worker scaling | Time to stop |
|---|---|---|---|---|
| [Cloud Run](https://docs.cloud.google.com/run/docs/about-instance-autoscaling) | processor and requests in progress per copy, both; default target 60% of each | averages over 1 minute (requests also over 10 minutes) | worker pools have a set number of copies; [an add-on built on KEDA](https://docs.cloud.google.com/run/docs/configuring/workerpools/crema-autoscaling), which you deploy yourself, scales them on outside signals | [10 s](https://docs.cloud.google.com/run/docs/container-contract) between the stop signal and the kill |
| [Azure Container Apps](https://learn.microsoft.com/en-us/azure/container-apps/scale-app) | requests in progress, open connections, processor, memory | requests: every 15 s | built in: uses KEDA, with custom rules | [30 s](https://learn.microsoft.com/en-us/azure/container-apps/application-lifecycle-management) |
| [Amazon ECS](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/service-auto-scaling.html) | processor, memory, own metrics | metrics arrive every minute | a "backlog per task" metric for queues, which you publish | not read |
| [Fly.io](https://fly.io/docs/launch/autoscale-by-metric/) | own metrics, through an autoscaler app you run yourself | every 15 s | the same app, for example on queue depth | not read |
| [Render](https://render.com/docs/scaling) | processor and memory only | not stated | not read; automatic scaling needs its Pro plan or higher | not read |

**What this means so far (own reading, before any run)**

- Both signals this test compares exist on managed platforms, so the API alone does not call for Kubernetes.
- A rule on waiting books is built in on Azure Container Apps; on Cloud Run, ECS and Fly.io it needs a part you run or a metric you publish.
- The app waits up to 20 s for running answers. Cloud Run's 10 s would cut longer answers off when it stops a copy that is still working; its page says this happens only in exceptional cases when it removes copies.
- Requests in progress (what the platforms count) is close to, but not the same as, answers in progress (what this test counts): reads are included.
