# IM Lab 部署与维护指南

> 适用环境：**IM Lab**（机房 Kubernetes 集群，内有 Splunk AO On-prem）。ACK 见 [DEPLOYMENT_REPORT.md](../DEPLOYMENT_REPORT.md)。

本文写给管理员：怎样把应用安装到 IM Lab，以及日常启停、切换、升级、回退和排障。演示步骤见 [IMLAB_DEMO.md](IMLAB_DEMO.md)，执行记录见 [records/imlab-record-20261226.md](records/imlab-record-20261226.md)。

本仓库是 Public，环境相关的值用占位符表示：

| 占位符 | 含义 |
| --- | --- |
| `<APP_HOST>` | 本应用的公网主机名，形如 `multi-agent-bank.<AO_DOMAIN>` |
| `<AO_DOMAIN>` | AO On-prem 的公网域名后缀 |
| `<OPS_NODE>` | 执行 `kubectl` 和 `helm` 的集群节点，本仓库的工作副本在 `/root/<WORKDIR>` |
| `<BUILD_HOST>` | 有 Docker 和 buildx 的镜像构建主机，工作副本在 `/root/<BUILD_WORKDIR>` |
| `<GOLDEN_WORKDIR>` | `<OPS_NODE>` 上 Golden Demo 的工作副本目录 |

## 1. 架构

```text
外网浏览器
  → OpenResty（公网证书，通配转发）→ 共享 ingress-nginx（NodePort）
      ├─ 每个请求先问 auth-url → Golden Demo 的认证服务 sao-golden-auth（只使用，不修改）
      └─ 命名空间 multi-agent-bank
           Ingress（自签 TLS）→ Service → Deployment（1 副本，Chainlit :8000）
                                            ├─→ 模型：AI Gateway（CPA）→ OpenAI gpt-6-luna；
                                            │        或直连百炼 qwen3.7-flash
                                            ├─→ Pinecone（只读，与 ACK 使用同一个 index）
                                            └─→ 仅 direct 模式：AO 内部服务
                                                 api:8088（管理调用）、ingest-service:8081（Trace 写入）
```

- **默认不插桩**：`none` 模式下，命名空间里没有 AO 的 Key 和 CA，Pod 没有 `SPLUNK_AO_*` 或 `GALILEO_*` 变量，进程不加载 AO SDK。
- **认证是共用的**：账号密码只保存在 Golden Demo 中，本项目不存。Golden Demo 的认证服务停止或被卸载时，按 nginx 外部认证的设计，本应用会无法访问，而不是变成免认证（没有为此停用 Golden 来实测）。
- **Ingress 一建立就能从公网访问**：OpenResty 对 `*.<AO_DOMAIN>` 做通配转发，所以部署脚本总是先确认认证有效，再启动应用。
- **只运行 1 个副本**：聊天状态在进程内。重启或切换插桩会丢失打开的聊天。

| 对象 | 由谁创建 | 说明 |
| --- | --- | --- |
| Deployment、Service、Ingress `multi-agent-bank` | Helm | 非 root（UID 999）、只读根文件系统，`/tmp`、`/home/app`、`.files` 为 emptyDir |
| ConfigMap `multi-agent-bank-config` | Helm | 非敏感配置 |
| ConfigMap `multi-agent-bank-prompt` | `10-prepare-namespace.sh` | 当前 supervisor prompt。不属于 Helm release，所以升级、回退、切换插桩都会保留它 |
| Secret `-runtime`、`-registry`、`-tls` | `10-prepare-namespace.sh` | 模型和 Pinecone 的 Key、镜像拉取凭据、自签证书 |
| Secret `-ao`、ConfigMap `ao-internal-ca` | `10-prepare-namespace.sh` | **只在 `direct` 模式存在** |

Helm values 中没有任何密钥，模板只按名称引用 Secret。

## 2. 人工准备

以下事项必须由人完成：

1. **确认 Golden Demo 已在运行**，因为本应用使用它的认证服务。
2. **准备构建机配置** `/root/<BUILD_WORKDIR>/kup.conf`，只需要 5 个键：`GALILEO_REGISTRY_SERVER`、`GALILEO_REGISTRY_USERNAME`、`GALILEO_REGISTRY_PASSWORD`、`GALILEO_IMAGE_REF`、`GALILEO_SOURCE_COMMIT`。后两个由构建脚本回写。第一次构建时，`GALILEO_IMAGE_REF` 填现有的 `<registry>/<repository>@sha256:<digest>`，脚本由它得到镜像仓库地址。
3. **准备部署配置** `/root/<WORKDIR>/kup.conf.imlab`：复制 [`kup.conf.imlab.example`](../kup.conf.imlab.example)，把每个 `ReplaceMe` 换成实际值。模型、Pinecone、镜像仓库的值与 ACK 的 `kup.conf` 相同；`IMLAB_AO_API_KEY` 使用 Golden Demo 的 Key，只在 `direct` 模式需要。
4. **上传这两个文件**，权限设为 0600。不要把密钥粘贴到 Web 终端，会话有录像；用文件上传，再比较两端的 `sha256sum`。

`IMLAB_CLUSTER_UID` 不是密钥，在 `<OPS_NODE>` 上查询：

```bash
kubectl get namespace kube-system -o jsonpath='{.metadata.uid}'
```

脚本用它确认当前集群是 IM Lab。不一致时，脚本不做任何修改就退出。

## 3. 安装

### 3.1 构建镜像（`<BUILD_HOST>`）

```bash
git clone git@github.com:highopes/galileo-demo.git /root/<BUILD_WORKDIR>
cd /root/<BUILD_WORKDIR>                  # 放入 kup.conf 后继续
tmux new -s mab-build
./scripts/build_push.sh
```

- 不要使用 `--recurse-submodules`。`upstream/splunk-ao-python` 会是空目录，这是正常的。
- 脚本要求工作树干净，会先以非 root 用户启动容器检查首页，再推送，最后打印 `Immutable reference` 和 `Source commit`。
- 把这两个值写入 `<OPS_NODE>` 上 `kup.conf.imlab` 的 `GALILEO_IMAGE_REF` 和 `GALILEO_SOURCE_COMMIT`。不要写入 ACK 的 `kup.conf`，除非你也要升级 ACK。
- 构建机上有其他业务，不要运行 `docker system prune`。

### 3.2 部署（`<OPS_NODE>`）

```bash
git clone git@github.com:highopes/galileo-demo.git /root/<WORKDIR> && chmod 700 /root/<WORKDIR>
cd /root/<WORKDIR>                        # 放入 kup.conf.imlab 后继续
bash deploy/imlab/10-prepare-namespace.sh
bash deploy/imlab/20-deploy.sh
bash deploy/imlab/40-verify.sh --chat
```

| 脚本 | 做什么 |
| --- | --- |
| `10-prepare-namespace.sh` | 创建命名空间、证书、Secret 和 prompt。可以重复执行；已有的证书和 prompt 会保留 |
| `20-deploy.sh` | 安装或升级 Helm release。应用未运行时，先以 0 副本安装并检查认证，再启动；启动过程中每秒检查一次，只要有无凭据请求得到应用的响应，就立即把副本数改为 0 |
| `40-verify.sh` | 按当前插桩模式检查 Pod、外部依赖、隔离和认证。`--chat` 会再问六个演示问题，会调用模型，需要几分钟 |

最后一行应为 `ALL PASS`。日志在 `/root/<WORKDIR>/.work/logs/`，不进 Git。

### 3.3 从外网确认

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://<APP_HOST>/      # 应为 401
```

然后在浏览器打开 `https://<APP_HOST>`，用 Golden Demo 的 Basic Auth 账号登录，发一个问题确认能收到回答。

## 4. 切换 Splunk AO 插桩

```bash
bash deploy/imlab/30-switch-instrumentation.sh status
bash deploy/imlab/30-switch-instrumentation.sh direct     # 用 SDK 直接插桩
bash deploy/imlab/30-switch-instrumentation.sh none       # 恢复默认
```

- 一条命令完成切换，大约 25 秒。选择会写回 `kup.conf.imlab`。
- **切换会替换 Pod，打开的聊天会丢失**。supervisor prompt 不变。
- `direct` 会创建 AO Key 和 CA；`none` 会删除它们。
- `direct` 的数据写入 AO Project `multi-agent-bank`、Agent Stream `direct-sdk`，第一次使用时自动创建。切回 `none` 后，已写入的数据仍留在 AO 中。

`direct` 模式的已知情况：

| 现象 | 说明 |
| --- | --- |
| Trace 走 `ingest-service`，管理调用走 `api` | 与 AO 的正式路由一致。`splunk-ao` 0.4.0 只有一个 API 地址，所以应用用 `AO_OTLP_ENDPOINT` 覆盖写入地址。它依赖 SDK 的内部实现，**升级 SDK 时要复核**，单元测试会检查 |
| retriever span 的输出为空 | SDK 0.4.0 总是附带一个空的脱敏字段，On-prem 因此清空显示。检索到的文本在它的父级 `pinecone_retrieval` tool span 中可以看到 |
| 使用千问时有 Token，没有成本 | AO 没有给出 `qwen3.7-flash` 的成本 |
| AO 不可达 | 每个新聊天多等约 5 秒，之后正常回答，只是没有 Trace |

SDK 不会报告写入失败。要确认 Trace 已写入，请看 AO 的日志（只读），应有来自本应用 Pod IP 的 `POST /otel/v1/traces 200`：

```bash
kubectl -n multi-agent-bank get pods -o wide
kubectl -n galileo logs deploy/ingest-service --since=10m | grep '/otel/v1/traces'
```

## 5. 切换 supervisor prompt

```bash
bash deploy/imlab/50-switch-prompt.sh status
bash deploy/imlab/50-switch-prompt.sh improved
bash deploy/imlab/50-switch-prompt.sh custom app/prompts/supervisor-baseline-openai.txt    # 约定的初始状态
```

初始 prompt 要与模型匹配：`gpt-6-luna` 用 `supervisor-baseline-openai.txt`，千问用 `supervisor-baseline-qwen.txt`。用错时，`gpt-6-luna` 会连信用卡问题也一起拒答。

Pod 不会重启。新 prompt 只对新聊天生效，请刷新页面或点击 **New Chat**。

`bash deploy/imlab/10-prepare-namespace.sh --reset-prompt` 可以把 prompt 恢复为 `kup.conf.imlab` 中配置的值。

## 6. 启停

```bash
kubectl -n multi-agent-bank scale deployment/multi-agent-bank --replicas=0    # 停止，外部返回 503
bash deploy/imlab/20-deploy.sh                                                # 启动，会先检查认证
```

## 7. 升级与回退

升级应用：

1. 提交并推送代码，在 `<BUILD_HOST>` 上 `git pull --ff-only`，然后运行 `./scripts/build_push.sh`。
2. 在 `<OPS_NODE>` 上 `git pull --ff-only`，更新 `kup.conf.imlab` 的 `GALILEO_IMAGE_REF` 和 `GALILEO_SOURCE_COMMIT`。
3. 运行 `bash deploy/imlab/20-deploy.sh`，再运行 `bash deploy/imlab/40-verify.sh`。

只改配置时，修改 `kup.conf.imlab` 后执行第 3 步。

回退：

```bash
helm -n multi-agent-bank history multi-agent-bank
bash deploy/imlab/90-rollback.sh              # 上一个版本
bash deploy/imlab/90-rollback.sh <revision>   # 指定版本
```

- 镜像、配置和插桩模式回到所选版本，`kup.conf.imlab` 中的插桩模式会同步更新。Secret 和 prompt 保持当前内容。
- 如果镜像也变了，脚本会提醒你修改 `GALILEO_IMAGE_REF`，否则下一次 `20-deploy.sh` 会重新部署新镜像。
- 首次安装会产生 0 副本的版本。回退到这种版本时应用是停止的，用第 6 节的命令启动。

## 8. 更换 Key、密码和证书

| 要换什么 | 步骤 |
| --- | --- |
| 模型 Key | 经 AI Gateway 时，上游 Key 在网关中更换，本应用不用动；网关发给本应用的 Key 更换后，按第 11 节重新运行切换命令 |
| Pinecone 的 Key；直连时的模型 Key | 修改 `kup.conf.imlab`，运行 `10-prepare-namespace.sh`，再运行 `20-deploy.sh`。Secret 变化会自动替换 Pod |
| 镜像仓库密码 | 修改 `kup.conf.imlab`，运行 `10-prepare-namespace.sh`。构建机的 `kup.conf` 也要改 |
| AO API Key | 与 Golden Demo 共用。**轮换时两个应用都要更新**。本应用修改 `IMLAB_AO_API_KEY`；如果当前是 `direct`，再运行 `10-prepare-namespace.sh` 和 `20-deploy.sh` |
| Basic Auth 密码 | 在 Golden Demo 中修改，本项目不需要做任何事 |
| 自签证书（3 年有效） | `kubectl -n multi-agent-bank delete secret multi-agent-bank-tls`，再运行 `10-prepare-namespace.sh` |

## 9. 排障

| 现象 | 处理 |
| --- | --- |
| **无凭据访问返回 200** | 认证失效。立即运行 `kubectl -n multi-agent-bank scale deployment/multi-agent-bank --replicas=0`，再排查 Ingress 的 `auth-url` 和 Golden 的认证服务 |
| 外网返回 404 | 集群中没有这个主机名的 Ingress：`kubectl -n multi-agent-bank get ingress` |
| 外网返回 503 | 应用已停止或未就绪：`kubectl -n multi-agent-bank get pods` |
| 账号正确仍反复要求密码，或所有请求都返回 5xx | 检查 Golden 的认证服务：`kubectl -n sao-golden get deployment,service sao-golden-auth`（只读） |
| 脚本报告 `not the IM Lab cluster` | 当前 `kubectl` 指向了其他集群，或 `IMLAB_CLUSTER_UID` 填错 |
| `ImagePullBackOff` | 检查镜像仓库凭据和 digest。不要临时换用其他镜像仓库 |
| 回答很慢，超过 1 分钟 | 使用千问时，多半是模型思考过久，见下文 |
| 第一次回答是编造的，或该答却拒答 | 模型偶尔会跳过工具或漏掉结果。新开聊天再问一次；`40-verify.sh --chat` 也会重试一次 |
| 追问时不记得上一句 | 这个应用没有启用对话记忆，每个问题独立处理。请把问题说完整 |
| `direct` 模式没有 Trace | 按第 4 节查看 `ingest-service` 日志；运行 `40-verify.sh` 检查内部地址和 CA |

**模型思考过久**（只在使用千问时出现）：`qwen3.7-flash` 默认先思考再回答，supervisor 收尾时可能生成几千个思考 token，偶尔停不下来。端点本身响应正常。IM Lab 把 `GALILEO_MODEL_REQUEST_TIMEOUT` 设为 60 秒，超时后自动重试；连续超时时，一个问题可能需要 2～3 分钟。不要用关闭思考来提速：实测关闭后模型不再查资料，会编造信用卡权益和利率。

## 10. 卸载

> 破坏性操作，需要明确决定。本次部署没有执行过。

```bash
helm -n multi-agent-bank uninstall multi-agent-bank
kubectl delete namespace multi-agent-bank
```

卸载不影响 AO 和 Golden Demo。AO 中的 Project `multi-agent-bank` 需要在 Console 中另行删除。

反过来，**卸载 Golden Demo 会使本应用无法访问**。需要先为本应用准备自己的认证服务，并修改 `IMLAB_AUTH_URL`。

## 11. 接入 AI Gateway（CPA）

模型请求经过集群内的 AI Gateway，上游 Key 只保存在网关中。网关的安装和切换脚本在 [cpa-sao](https://github.com/highopes/cpa-sao) 仓库，两份工作副本在同一个节点上：

```bash
cd /root/<CPA_WORKDIR>
bash deploy/scripts/50-connect-bank.sh /root/<WORKDIR> status
bash deploy/scripts/50-connect-bank.sh /root/<WORKDIR> gateway --headers    # 经网关，使用 OpenAI gpt-6-luna
bash deploy/scripts/50-connect-bank.sh /root/<WORKDIR> upstream             # 恢复直连百炼 qwen3.7-flash
```

- 一条命令同时切换地址、Key、模型和匹配的初始 prompt，并写回 `kup.conf.imlab`。**会替换 Pod，打开的聊天会丢失，prompt 恢复为初始状态**。
- Pinecone 保持直连。它是业务数据服务，不是模型。
- `--headers` 打开下面的开关。

**会话请求头**：`IMLAB_MODEL_GATEWAY_HEADERS="true"` 时，应用在每个模型请求中带上 `X-Session-ID`（聊天的会话 ID）和 `X-Agent-Id`（发出请求的 Agent 名），网关据此把请求归到同一个会话和正确的 Agent。对应的环境变量是 `APP_MODEL_GATEWAY_HEADERS`，默认 `false`，不发送任何额外请求头；ACK 不设置它，行为不变。直连模型厂商时保持关闭。

**与直接插桩的关系**：第 4 节的 `direct` 会在应用内记录 Trace。网关启用观测插件后，两处同时打开会重复记录同一段对话，切换到 `direct` 前要先在网关中关闭对本应用的观测。
