# NAS 部署模板

该目录是 NAS 插件化部署的模板说明，适用于群晖、威联通或其他可运行 Docker / Python 服务的私有设备。

## 推荐目录

```text
/volume1/docker/ai-file-sorter/app
/volume1/docker/ai-file-sorter/data
/volume1/docker/ai-file-sorter/watched
/volume1/docker/ai-file-sorter/output
```

## 核心服务

- `workbench`：启动 FastAPI 工作台。
- `scheduler`：启动后台队列调度器。
- `watcher`：监听 NAS 共享目录中的新增文件。

## 权限建议

- 为服务创建单独 NAS 用户。
- 只授予 watched、output、data 目录读写权限。
- 不要把整个 NAS 根目录加入 `allowed_roots`。
- 局域网访问时配置 `server.access_token`。

## 启动参考

```bash
python doc_manager/main.py serve --host 0.0.0.0 --port 8765
python doc_manager/main.py queue run --loop
python doc_manager/main.py watch --root /watched --output /output --classified-output /classified
```
