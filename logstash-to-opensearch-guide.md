# Logstash 8.7.0 对接 OpenSearch 操作指南

> 适用场景：从 Elasticsearch 7.10 换到 Amazon OpenSearch Service，Logstash 版本保持 8.7.0 不变。
> 已在 demo 环境验证：OpenSearch 3.7 + Logstash 8.7.0 + logstash-output-opensearch 2.1.1。

## 结论

Logstash 这边只要做两件事：**安装 `logstash-output-opensearch` 插件**，再**把配置里的 `output` 段改掉**。`input` 和 `filter` 都不用动。

不能继续用 Logstash 自带的 `elasticsearch` output。它会报错 `Could not connect to a compatible version of Elasticsearch`，即使在 OpenSearch 上打开兼容模式也一样。

---

## 第 1 步：安装插件

### 在线安装（机器能访问 rubygems.org）

```bash
sudo /usr/share/logstash/bin/logstash-plugin install logstash-output-opensearch
```

### 离线安装（生产机不能出网）

```bash
# 1) 在一台能上网、同样装了 Logstash 8.7.0 的机器上打离线包
/usr/share/logstash/bin/logstash-plugin prepare-offline-pack \
  --output /tmp/logstash-output-opensearch.zip logstash-output-opensearch

# 2) 把 zip 拷到生产机上安装
sudo /usr/share/logstash/bin/logstash-plugin install file:///tmp/logstash-output-opensearch.zip
```

### 确认安装成功

```bash
/usr/share/logstash/bin/logstash-plugin list --verbose | grep opensearch
# 输出示例：logstash-output-opensearch (2.1.1)
```

---

## 第 2 步：修改 output

管道配置文件一般放在 `/etc/logstash/conf.d/*.conf`。

### 改之前（Elasticsearch）

```ruby
output {
  elasticsearch {
    hosts       => ["https://es.example.com:9200"]
    user        => "logstash"
    password    => "${ES_PWD}"
    index       => "app-%{+YYYY.MM.dd}"
    ilm_enabled => false
  }
}
```

### 改之后：方式 A，用户名密码认证

```ruby
output {
  opensearch {
    hosts    => ["https://vpc-xxxx.us-east-1.es.amazonaws.com:443"]
    user     => "logstash"
    password => "${OS_PWD}"
    ssl      => true
    ssl_certificate_verification => true
    index    => "app-%{+YYYY.MM.dd}"
  }
}
```

密码建议放进 Logstash keystore，不要明文写在配置里：

```bash
sudo /usr/share/logstash/bin/logstash-keystore --path.settings /etc/logstash create   # 第一次使用时
sudo /usr/share/logstash/bin/logstash-keystore --path.settings /etc/logstash add OS_PWD
```

### 改之后：方式 B，IAM 认证（推荐，Logstash 跑在 EC2/ECS/EKS 上时可用）

```ruby
output {
  opensearch {
    hosts     => ["https://vpc-xxxx.us-east-1.es.amazonaws.com:443"]
    auth_type => { type => "aws_iam" region => "us-east-1" service_name => "es" }
    ssl       => true
    ssl_certificate_verification => true
    index     => "app-%{+YYYY.MM.dd}"
  }
}
```

凭证直接取自实例角色，主机上不存密码。在 OpenSearch 端，要把这个 IAM role 映射到有写入权限的角色上。

### 改写对照

| 项目 | 怎么改 |
|---|---|
| 插件名 | `elasticsearch { }` 改为 `opensearch { }` |
| 端口 | AWS 托管域用 **443**，不是 9200 |
| `hosts` `user` `password` `index` `document_id` `action` `manage_template` `template` `template_name` | 写法不变 |
| `ilm_enabled` `ilm_policy` `ilm_rollover_alias` 等 `ilm_*` 参数 | **删除**。生命周期改用 OpenSearch 的 ISM 策略，在集群里配置 |
| `cloud_id` `cloud_auth` `api_key` | **删除**，这些是 Elastic 专有参数 |
| TLS 证书 | AWS 托管域证书由公共 CA 签发，不需要配 `cacert`；自建集群用自签证书时才要配 `cacert` |

---

## 第 3 步：验证

```bash
# 1) 检查配置语法
sudo /usr/share/logstash/bin/logstash --path.settings /etc/logstash -t

# 2) 重启服务
sudo systemctl restart logstash

# 3) 看日志：出现 "Restored connection to OpenSearch instance" 说明连接成功
sudo journalctl -u logstash -f | grep -E "OpenSearch|ERROR"
```

最后在 OpenSearch Dashboards 里确认索引已生成、文档数正确：

```
GET _cat/indices/app-*?v
```

---

## 附：OpenSearch 端要提前准备的东西（不属于 Logstash 改动）

1. **网络**：VPC 域的安全组要放行 Logstash 主机访问 443。
2. **Logstash 写入角色**：开启了 FGAC 时需要创建，示例如下。

   ```json
   PUT _plugins/_security/api/roles/logstash_writer
   {
     "cluster_permissions": ["cluster_monitor", "cluster_composite_ops",
                             "indices:admin/template/*", "indices:admin/index_template/*"],
     "index_permissions": [{ "index_patterns": ["app-*"],
                             "allowed_actions": ["crud", "create_index", "manage"] }]
   }

   PUT _plugins/_security/api/rolesmapping/logstash_writer
   { "users": ["logstash"] }
   ```

   使用 IAM 认证（方式 B）时，把 rolesmapping 里的 `users` 换成 `"backend_roles": ["<IAM role ARN>"]`。
3. **索引模板**：把 ES 7.10 的模板迁过来，并去掉里面跟 mapping type 相关的写法。
4. **ISM 策略**：用来替代原来的 ILM，例如按天滚动、N 天后删除。
