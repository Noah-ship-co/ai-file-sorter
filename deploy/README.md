# 私有化部署说明

本目录提供小团队或 NAS 场景的部署参考。当前项目默认仍以本机模式运行，私有化部署时建议遵守两个原则：

- 文件和模型都留在内网或本机，不上传到公网模型服务。
- 对外暴露服务前先配置 `config/policies.json` 的 `allowed_roots`。

## 本机工作台

```powershell
.\scripts\start_workbench.ps1 -HostName 127.0.0.1 -Port 8765
```

## 局域网工作台

仅在可信内网中使用：

```powershell
.\scripts\start_workbench.ps1 -HostName 0.0.0.0 -Port 8765
```

## 目录监听

```powershell
.\scripts\start_watch.ps1 -Roots "D:\Downloads","D:\WeChat Files" -Output "D:\分类结果" -ClassifiedOutput "D:\整理后文件"
```

## 后台队列调度

```powershell
python doc_manager\main.py queue add --job-action index-build --interval-minutes 1440
python doc_manager\main.py queue add --job-action retry-failed --interval-minutes 120
.\scripts\start_scheduler.ps1
```

## 访问控制

局域网部署前建议阅读：

```text
deploy\access-control.md
```

## 本地打包

```powershell
.\scripts\package_local.ps1
```

## Windows 自启动

```powershell
.\scripts\install_windows_tasks.ps1 -ProjectRoot "D:\file exchange"
```

会创建两个计划任务：

- `AIFileSorter-Workbench`
- `AIFileSorter-Scheduler`

## NAS 模板

NAS 部署参考：

```text
deploy\nas\README.md
```

## Docker Compose 参考

`docker-compose.yml` 只提供服务编排参考。涉及 GPU、Ollama 模型目录和宿主机文件目录时，需要按实际 NAS 或服务器环境调整挂载路径。
