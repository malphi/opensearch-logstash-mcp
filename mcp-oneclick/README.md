# OpenSearch MCP Server 部署与使用指南

用一个 CloudFormation 模板，在 Amazon Bedrock AgentCore 上部署 OpenSearch MCP Server，让 AI 助手（Claude Code、自研 Agent 等）通过 MCP 查询 OpenSearch。

- 适用范围：**公网访问**的 Amazon OpenSearch Service 域。VPC 内的域不适用。
- 模板文件：`opensearch-mcp-server.yaml`
- MCP Server：开源的 `opensearch-mcp-server-py` 0.12.0，默认只读。

```
MCP 客户端 ──(OAuth token)──> AgentCore Runtime ──(IAM 签名)──> OpenSearch 域
```

## 一、前提

- 区域支持 Bedrock AgentCore Runtime（例如 us-east-1、us-west-2）。
- 部署人有权限创建 IAM 角色、ECR、CodeBuild、Lambda、Cognito 和 AgentCore Runtime。
- 有 OpenSearch 域的管理员权限（第三步授权时用）。

## 二、安装：部署 CloudFormation stack

**控制台**：CloudFormation → Create stack → Upload a template file → 选择 `opensearch-mcp-server.yaml` → 填参数 → 勾选 IAM 确认框 → 创建。

**命令行**：

```bash
aws cloudformation create-stack --stack-name opensearch-mcp \
  --template-body file://opensearch-mcp-server.yaml \
  --capabilities CAPABILITY_IAM \
  --parameters ParameterKey=OpenSearchEndpoint,ParameterValue=https://search-xxx.us-east-1.es.amazonaws.com
```

| 参数 | 必填 | 说明 |
|---|---|---|
| `OpenSearchEndpoint` | 是 | 域的公网 endpoint，以 `https://` 开头，不带路径和结尾的 `/` |
| `OpenSearchDomainName` | 否 | 域的名称（不是 endpoint）。填了以后，MCP Server 的 IAM 权限只限这一个域；留空则可读本账号本区域的所有域。建议填写 |
| `OpenSearchRegion` | 否 | 域所在区域，留空表示和 stack 同区域 |
| `AgentName` | 否 | MCP Server 名称，默认 `opensearch_mcp_server` |
| `AllowWrite` | 否 | 是否允许写入类操作，默认 `false` |

部署约需 5 到 10 分钟（其中镜像构建约 3 分钟）。完成后在 stack 的 **Outputs** 页拿到下面这些值：

| 输出 | 用途 |
|---|---|
| `MCPServerEndpoint` | MCP 访问地址 |
| `TokenEndpoint` | 获取 token 的地址 |
| `ClientId` | OAuth 客户端 ID |
| `GetClientSecretCommand` | 一条 CLI 命令，运行后得到客户端密钥 |
| `ExecutionRoleArn` | MCP Server 访问 OpenSearch 时使用的 IAM 角色 |

## 三、配置：在 OpenSearch 里给 MCP Server 授权

MCP Server 用 `ExecutionRoleArn` 这个角色访问 OpenSearch。是否需要额外授权，取决于域有没有开启细粒度访问控制（FGAC）。

| 域的类型 | 需要做什么 |
|---|---|
| 没有开启 FGAC | **不需要任何操作**，stack 建好后直接可用 |
| 开启了 FGAC | 域的管理员做一次角色映射（见下） |

**域没有开启 FGAC**：模板已经给这个角色加了只读的 IAM 权限（`es:ESHttpGet`、`es:ESHttpHead`、`es:ESHttpPost`），域和 stack 在同一个账号时这就够了，不用改域的访问策略。

**域开启了 FGAC**：用管理员账号登录 OpenSearch Dashboards，在 Dev Tools 里执行。`index_patterns` 改成允许 MCP 读取的索引。

```json
PUT _plugins/_security/api/roles/mcp_reader
{
  "cluster_permissions": ["cluster_monitor", "indices:data/read/msearch", "indices:data/read/scroll*"],
  "index_permissions": [{
    "index_patterns": ["logstash-*"],
    "allowed_actions": ["read", "indices_monitor", "indices:admin/mappings/get",
                        "indices:admin/get", "indices:admin/validate/query"]
  }]
}

PUT _plugins/_security/api/rolesmapping/mcp_reader
{ "backend_roles": ["<ExecutionRoleArn>"] }
```

做完后，MCP 只能读 `index_patterns` 范围内的索引，范围外的索引会返回 403。

> **如果域是创建之后才开启 FGAC 的**：AWS 会自动建一个 `default_role`，拥有全部权限并映射给所有用户（`*`）。它存在时，MCP 不做上面的映射也能访问所有索引，`index_patterns` 的限制不起作用。可以这样检查：
>
> ```json
> GET _plugins/_security/api/rolesmapping/default_role
> ```
>
> 要让限制生效，需要删除这个映射：`DELETE _plugins/_security/api/rolesmapping/default_role`。删除会影响所有依赖它的 IAM 用户和应用，删之前先确认它们都已经有自己的角色映射。

**备选方式（域没有开启 FGAC 时）**：如果不想依赖角色自身的 IAM 权限，也可以在域的访问策略里加一条，点名允许这个角色。两种方式任意一种生效即可。

```json
{
  "Effect": "Allow",
  "Principal": { "AWS": "<ExecutionRoleArn>" },
  "Action": ["es:ESHttpGet", "es:ESHttpHead", "es:ESHttpPost"],
  "Resource": "arn:aws:es:<region>:<账号ID>:domain/<域名>/*"
}
```

## 四、调用 MCP

### 1. 获取 token

```bash
export TOKEN_ENDPOINT="<TokenEndpoint>"
export CLIENT_ID="<ClientId>"
export CLIENT_SECRET="$(<运行 GetClientSecretCommand 输出的那条命令>)"
export MCP_URL="<MCPServerEndpoint>"

export TOKEN=$(curl -s -X POST "$TOKEN_ENDPOINT" \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d "grant_type=client_credentials&client_id=$CLIENT_ID&client_secret=$CLIENT_SECRET" \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])')
```

token 有效期 60 分钟，过期后重新获取。

### 2. 快速验证

```bash
curl -s -X POST "$MCP_URL" \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
```

返回里能看到 `ListIndexTool`、`SearchIndexTool` 等工具名，说明 MCP Server 工作正常。

### 3. 接入 Claude Code

```bash
claude mcp add --transport http opensearch "$MCP_URL" \
  --header "Authorization: Bearer $TOKEN"
```

重启 Claude Code，用 `/mcp` 确认已连接，然后直接提问，例如"列出 OpenSearch 里的索引"。token 过期后先 `claude mcp remove opensearch`，再用新 token 重新添加。

### 4. 接入其他 MCP 客户端

支持 Streamable HTTP 的客户端，按下面的内容配置（具体字段名以客户端文档为准）：

```json
{
  "mcpServers": {
    "opensearch": {
      "type": "http",
      "url": "<MCPServerEndpoint>",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

### 5. 在自己的程序里调用

`examples/mcp_client.py` 是一个完整的 Python 示例：获取 token、连接、列出工具、调用一个工具。需要 Python 3.10 以上。

```bash
uv run --with "mcp>=2" python examples/mcp_client.py
```

## 五、可用工具

| 工具 | 作用 |
|---|---|
| `ListIndexTool` | 列出索引 |
| `IndexMappingTool` | 查看索引的字段和类型 |
| `SearchIndexTool` | 用查询 DSL 搜索 |
| `CountTool` | 统计文档数 |
| `MsearchTool` | 一次执行多个搜索 |
| `ExplainTool` | 解释某条文档为什么匹配或不匹配 |
| `GetShardsTool` | 查看分片信息 |
| `ClusterHealthTool` | 查看集群健康状态 |
| `GenericOpenSearchApiTool` | 调用其他 OpenSearch API（`AllowWrite=false` 时只能读） |

## 六、常见问题

| 现象 | 原因和处理 |
|---|---|
| 返回 401 `Missing Authentication Token` | 没带 token，或 token 已过期，重新获取 |
| 工具调用返回 403 `security_exception` | 域开了 FGAC：第三步的角色映射没做，或 `index_patterns` 没覆盖要查的索引 |
| 列出索引时返回 403，但搜索指定索引正常 | 角色只允许部分索引时，不带索引名的"列出全部索引"会被拒绝。提问或调用时带上索引名或通配符，例如 `logstash-*` |
| 工具调用返回 403 `User: ...assumed-role/... is not authorized` | 域没开 FGAC：检查 `OpenSearchDomainName` 是否填成了别的域名。权限变更后要等大约 1 分钟才生效 |
| 工具调用报连接错误或超时 | `OpenSearchEndpoint` 填错，或域不是公网访问 |
| stack 创建失败在 `ImageBuild` | 镜像构建失败，到 CodeBuild 控制台看构建日志；常见原因是账号限制了 CodeBuild 访问公网 |
| Python 示例结束时打印 `Session termination failed: 404` | 可以忽略。MCP Server 是无状态的，没有会话可关闭，不影响结果 |
| Runtime 状态是 Ready 但调用报错 | Ready 只表示配置就绪；实际错误在 CloudWatch 日志组 `/aws/bedrock-agentcore/runtimes/<Runtime ID>-DEFAULT` |

## 七、安全说明

- MCP 入口在公网上，凭 token 即可调用。`CLIENT_SECRET` 和 token 要按密钥保管，不要写进代码仓库。
- 保持 `AllowWrite=false`，并且在 OpenSearch 里只授予读权限。
- 查询结果会发给 AI 模型。含敏感数据的索引不要放进 `index_patterns`。

## 八、卸载

```bash
aws cloudformation delete-stack --stack-name opensearch-mcp
```

stack 创建的资源会全部删除。第三步在 OpenSearch 里建的角色和映射需要手动删除。
