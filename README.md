# Multi-Agent Banking Chatbot

这是一个用于演示的多 Agent 银行助手：Chainlit 聊天界面，背后由 LangGraph supervisor 把问题分给信用卡 Agent（检索 Pinecone 中的产品文档）或信用评分 Agent（固定返回演示值 `550`）。初始 supervisor prompt 故意不完整，用来展示“Agent 和 Tool 都正常，用户却得不到答案”的问题，以及怎样定位和修复它。

同一份应用代码支持两个 Kubernetes 环境。

## 两个环境

| | ACK | IM Lab |
| --- | --- | --- |
| 集群 | 阿里云 ACK，由 [alicloud-ack-byocni](https://github.com/highopes/alicloud-ack-byocni) 管理 | 机房集群，内有 Splunk AO On-prem |
| 默认是否接入 Splunk AO | **接入**（SDK 直接插桩） | **不接入**，是一个 Splunk AO 看不到的普通 AI 应用 |
| Splunk AO 后端 | 外部后端，由 `kup.conf` 的 Console URL 决定 | 可选：同集群的 Splunk AO On-prem |
| 部署方式 | `./kup --galileo-only` | Helm + `deploy/imlab/` 脚本 |
| 私有配置文件 | `kup.conf` | `kup.conf.imlab` |
| 访问方式 | `kubectl port-forward` | 公网 HTTPS + Basic Auth（与 Golden Demo 共用认证服务） |
| 切换 prompt | `./scripts/switch_prompt.sh` | `bash deploy/imlab/50-switch-prompt.sh` |
| 模型 | 直连百炼 `qwen3.7-flash` | 经 AI Gateway 使用 OpenAI `gpt-6-luna`，可切回直连百炼 |
| Pinecone 数据 | 直连，同一个 index | 与 ACK 相同 |

两套命令不要混用。`./kup` 会拒绝 `kup.conf.imlab`，`deploy/imlab/` 的脚本会拒绝不是 IM Lab 的集群。

## Splunk AO 插桩开关

应用环境变量 `AO_INSTRUMENTATION` 决定是否使用 Splunk AO SDK：

| 值 | 行为 |
| --- | --- |
| `none` | 不加载 `splunk_ao`，不需要任何 AO 配置，也不联系 AO |
| `direct` | 用 `splunk-ao` SDK 记录 Session 和 Trace。AO 不可用时应用仍能回答 |
| 未设置 | 等同 `direct`，所以 ACK 的 manifest 不需要修改 |
| 其他值（包括空字符串） | 启动时报错退出 |

- **ACK**：不设置这个变量，保持插桩。
- **IM Lab**：默认 `none`。用 `bash deploy/imlab/30-switch-instrumentation.sh none|direct` 切换，不要手工改环境变量。

模型端点 `APP_MODEL_BASE_URL` 与插桩开关互相独立。它必须是 HTTPS；唯一的例外是集群内的 Service 地址（主机名以 `.svc.cluster.local` 结尾）可以用 HTTP，用于集群内的 AI Gateway，见 [IMLAB_DEPLOYMENT.md 第 11 节](documentation/IMLAB_DEPLOYMENT.md#11-接入-ai-gatewaycpa)。

经 AI Gateway 时，`APP_MODEL_GATEWAY_HEADERS=true` 让应用在模型请求中带上会话 ID 和 Agent 名。默认 `false`，不发送额外请求头，ACK 不需要设置。

## 我要做什么

| 任务 | 文档 |
| --- | --- |
| 在 ACK 上演示 | [documentation/ACK_DEMO.md](documentation/ACK_DEMO.md) |
| 在 IM Lab 上演示 | [documentation/IMLAB_DEMO.md](documentation/IMLAB_DEMO.md) |
| 第一次安装到 ACK | [DEPLOYMENT_REPORT.md](DEPLOYMENT_REPORT.md) |
| 安装到 IM Lab，以及日常维护、升级、回退、排障 | [documentation/IMLAB_DEPLOYMENT.md](documentation/IMLAB_DEPLOYMENT.md) |
| 构建和推送镜像 | [DEPLOYMENT_REPORT.md 第 12 节](DEPLOYMENT_REPORT.md#12-构建冒烟推送不可变镜像)，两个环境共用同一个镜像仓库 |
| 查看 IM Lab 的部署和验证记录 | [documentation/records/imlab-record-20261226.md](documentation/records/imlab-record-20261226.md) |
| 创建、销毁或运维 ACK 集群 | [alicloud-ack-byocni](https://github.com/highopes/alicloud-ack-byocni) |

## 目录

| 路径 | 内容 |
| --- | --- |
| `app/` | 应用源码、prompt、测试、Pinecone 源文档 |
| `scripts/` | 构建镜像、模型预检、切换 prompt、准备 Pinecone |
| `kup`、`ns_galileo/`、`kup.conf.example` | ACK 部署 |
| `deploy/`、`kup.conf.imlab.example` | IM Lab 部署 |
| `documentation/` | 演示剧本、IM Lab 运维文档、执行记录 |
| `upstream/` | Splunk 官方示例，只作参考 |

运行离线测试（Python 3.12，依赖见 `app/requirements.lock`）：

```bash
cd app && python -m unittest discover -s tests
```

本仓库是 Public。`kup.conf`、`kup.conf.imlab` 和 kubeconfig 含密钥，已被 Git 忽略，不要提交。
