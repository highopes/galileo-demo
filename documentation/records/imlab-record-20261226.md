# 工程记录：部署到 IM Lab（2026-12-26 至 2026-12-27）

本文记录这次部署做了什么、验证了什么，已脱敏。安装和维护请看 [IMLAB_DEPLOYMENT.md](../IMLAB_DEPLOYMENT.md)，演示请看 [IMLAB_DEMO.md](../IMLAB_DEMO.md)，占位符含义也在那里。

## 结果

| 项 | 状态 |
| --- | --- |
| 最终状态 | `none`（不插桩），初始 prompt（`custom`），1 副本，`40-verify.sh --chat` ALL PASS |
| 镜像 | 源码提交 `0321c75`，digest `sha256:36202e2c95c89ed37b03d36dff0f475e259a25bba33886c916de535e3cb6e07c` |
| ACK | 没有连接或修改。`kup`、ACK manifest 没有改动，仍使用旧镜像 |
| AO 和 Golden Demo | Helm revision 与开始前相同，对象列表没有变化；Golden 的 `40-verify.sh` ALL PASS |

## 执行过程

1. **应用代码**：增加 `AO_INSTRUMENTATION` 开关；`none` 时不加载 AO SDK。模型端点允许集群内 Service 使用 HTTP。12 个离线测试通过。用 ACK 的变量集合（没有新开关）运行，行为与原来一致。
2. **镜像**：在 `<BUILD_HOST>` 构建并推送。在只读根文件系统下以 `none` 启动正常；开关填非法值时启动失败；镜像文件扫描没有发现密钥和环境信息。
3. **准备命名空间**：用临时 Pod 实测镜像可以拉取。准备脚本重复执行，对象没有变化。
4. **发布**：先确认共享认证有效（无凭据 401、错误凭据 401、正确凭据 204），再以 0 副本安装（503），最后启动应用。NodePort 和公网的无凭据请求全部是 401，包括 WebSocket 升级请求。整个过程没有出现过无凭据的 200。用户在浏览器登录并完成对话。
5. **`none`**：Pod 没有 AO 变量，命名空间没有 AO Key 和 CA。六个问题期间，AO 的 `api` 和 `ingest-service` 日志中没有来自该 Pod 的请求，Console 中没有新数据。
6. **`direct`**：`ingest-service` 收到来自该 Pod 的 `POST /otel/v1/traces`，全部返回 200。六个问题对应六条 Trace，Console 中可以展开 supervisor、Agent、LLM、Tool、retriever。Token 有数据，成本没有。
7. **切换、回退和日常操作**：切换插桩约 25 秒。回退在 `direct` 和 `none` 之间双向实测。停止、启动、重建证书、Secret 变化后自动替换 Pod，都已实测。
8. **密钥检查**：在日志、全部 Helm 版本、ConfigMap、Pod 日志和仓库中搜索实际密钥，没有命中。

用模拟的 `kubectl` 在本机验证，没有在集群上触发：应用被无凭据访问时自动缩到 0 副本；脚本拒绝在其他集群上执行；`./kup` 拒绝 IM Lab 的配置文件；`switch_prompt.sh` 不带新参数时的行为与旧版相同。

## 发现和决定

| 事项 | 结论 |
| --- | --- |
| `splunk-ao` 0.4.0 写入 On-prem | 可用。Trace 写入 `ingest-service`，管理调用走 `api`，没有使用备用方案 |
| retriever span 输出为空 | SDK 总是附带空的脱敏字段，AO 因此清空显示。检索文本在父级 tool span 中可见，所以没有修改 SDK |
| AO 不可达 | 实测拒绝连接和无响应两种情况，新聊天都多等约 5 秒，回答正常 |
| 模型偶尔很慢 | 端点 1～2 秒就开始返回，慢是因为模型思考过久，见过超过 290 秒仍未结束。用户决定把 IM Lab 的超时从 120 秒改为 60 秒，靠重试恢复 |
| 关闭模型思考 | 很快，但模型不再查资料，会编造权益和利率，因此不采用 |
| 问题 4 在修复后仍不稳定 | 模型多数时候反问信用分。剧本改用问题 2 作为主要证据 |
| 应用没有对话记忆 | 原有行为，与这次改动无关。追问需要把问题说完整 |
| prompt 不放在 Helm release 中 | 这样升级、回退和切换插桩都不会重置它 |

## 遗留

- AI Gateway 尚未安装，对比表的那一列待实测。
- AO 中的 Project `multi-agent-bank` 保留了验证时写入的 11 条 Trace。
- 升级 `splunk-ao` 时，要复核写入地址的覆盖方式和 retriever 输出。
