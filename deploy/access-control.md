# 访问控制说明

项目默认只监听 `127.0.0.1`，不需要访问令牌。如果要在局域网中开放工作台，建议设置访问令牌。

## 设置令牌

```powershell
python doc_manager\main.py policy set --key server.access_token --value "替换为你的长随机令牌"
```

设置后，访问 `/api/*` 接口必须提供令牌：

```text
X-AI-File-Sorter-Token: 替换为你的长随机令牌
```

也可以临时通过查询参数传入：

```text
http://服务器:8765/api/health?token=替换为你的长随机令牌
```

Web 工作台右上角提供访问令牌输入框。保存后，令牌会保存在当前浏览器的本地存储中，并自动用于后续 API 请求。

## 关闭令牌

```powershell
python doc_manager\main.py policy set --key server.access_token --value ""
```

## 建议

- 局域网部署时不要使用简单密码。
- 不要把服务直接暴露到公网。
- 通过 `allowed_roots` 限制服务可访问的文件目录。
