# 知图

知图是一个电子书知识图谱与复习管理系统。管理员上传资料并校订 AI 生成的节点和关系，游客浏览发布后的图谱，注册用户保存个人复习计划。项目原型使用 Flask、SQLAlchemy、MySQL 和浏览器 Canvas，开发和测试也可以使用 SQLite。

课程作业内容、提示词、修改记录和结果见 [AI 大作业实验报告](AI大作业实验报告.md)。

## 本地演示

在此项目目录执行以下 PowerShell 命令。Python 3.11 或以上版本可用。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m flask --app reviewer init-db
.\.venv\Scripts\python.exe -m flask --app reviewer seed-demo
.\.venv\Scripts\python.exe -m flask --app reviewer create-admin
.\.venv\Scripts\python.exe -m flask --app reviewer run
```

打开 <http://127.0.0.1:5000>。演示笔记为本项目自编的《操作系统 · 虚拟内存》，已复核图谱可以直接浏览。创建管理员时在终端输入用户名和密码。管理员可从「内容管理」查看原文和草稿，游客可直接打开图谱，普通读者通过注册进入复习清单。

初始化数据库后也可运行 `python -m flask --app reviewer seed-demo --number-theory`，导入《数论基础 · 知识网络》。命令使用项目随附的 JSON 与短摘录，不需要模型 API。正式部署时在目标数据库配置下执行同一命令即可。

## 接入真实模型

部署时把下列值设置为环境变量。开发时，Web 和后台 worker 分别在两个终端运行，两个终端使用同一个数据库配置。模型配置只需提供给 worker。

| 变量 | 值 |
| --- | --- |
| `KG_LLM_BASE_URL` | OpenAI 兼容 Chat Completions 的基础地址，例如 `https://api.openai.com/v1`。程序会追加 `/chat/completions`。 |
| `KG_LLM_MODEL` | 模型服务中已经启用的模型标识。 |
| `KG_LLM_API_KEY` | 只在服务端设置的模型密钥。本机模型端点允许留空。 |
| `KG_LLM_JSON_MODE` | 默认 `1`。若使用的兼容端点不接受 `response_format`，设为 `0`，仍会检查返回的 JSON。 |

启动抽取 worker 后，以管理员身份导入带文字层的 PDF、UTF-8 TXT 或 Markdown。PDF 可以限制起止页，物理页码会保留。一次最多 250 页、20 万字符、12 MB。分块数及结果随任务显示。

```powershell
.\.venv\Scripts\python.exe -m flask --app reviewer worker
.\.venv\Scripts\python.exe -m reviewer.evaluation --live --output .evidence/live-comparison.json
```

第二条命令用于课程的对照实验，会产生两次模型调用。可从另一终端运行，也可以先停止 worker 后运行。对照报告会保存输入、两组提示词、模型原始返回和评分，密钥由环境变量提供。

## MySQL 和服务器部署

1. 建立一个独立的 MySQL 8.x 数据库和应用用户，连接使用 `utf8mb4`。初始化阶段需要建表权限。为应用、worker 与初始化命令提供相同的 `KG_DATABASE_URL`。
2. 设置下面的运行变量，把具体值保存在服务器的服务配置中。

   | 变量 | 作用 |
   | --- | --- |
   | `KG_ENV=production` | 启用生产模式和安全会话 Cookie。 |
   | `KG_DATABASE_URL` | `mysql+pymysql://应用用户:密码@127.0.0.1:3306/数据库名?charset=utf8mb4`。用户名和密码内的特殊字符需做 URL 编码。 |
   | `KG_SECRET_KEY` | 独立随机值，至少 32 字符。可用 `python -c "import secrets; print(secrets.token_hex(32))"` 生成。 |
   | `KG_TRUST_PROXY=1` | 仅在应用确实位于一层反向代理后启用。 |
   | `KG_LLM_*` | 按上节配置后台 worker。 |

3. 在项目目录安装依赖，创建数据库表和管理员，按需导入演示资料。下面是 Linux 服务端命令。

   ```sh
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements.txt
   .venv/bin/python -m flask --app reviewer init-db
   .venv/bin/python -m flask --app reviewer create-admin
   .venv/bin/python -m flask --app reviewer seed-demo
   ```

4. 由服务管理器分别启动两个进程，工作目录均设为项目目录。

   ```sh
   .venv/bin/waitress-serve --host=127.0.0.1 --port=8080 --call reviewer:create_app
   .venv/bin/python -m flask --app reviewer worker
   ```

5. 在现有 HTTPS 站点中反向代理到 `127.0.0.1:8080`，上传上限设为 13 MB。下面的 Nginx 片段放入对应上下文。配置完用 HTTPS 打开站点，走一遍登录、导入、发布和复习。

   ```nginx
   # http context
   limit_req_zone $binary_remote_addr zone=knowledge_auth:10m rate=12r/m;

   # HTTPS server context
   client_max_body_size 13m;

   location ~ ^/(login|register)$ {
       limit_req zone=knowledge_auth burst=8 nodelay;
       proxy_pass http://127.0.0.1:8080;
       proxy_set_header Host $host;
       proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
       proxy_set_header X-Forwarded-Proto $scheme;
   }

   location / {
       proxy_pass http://127.0.0.1:8080;
       proxy_set_header Host $host;
       proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
       proxy_set_header X-Forwarded-Proto $scheme;
   }
   ```

本地 SQLite 和演示数据属于开发环境。线上备份主要覆盖 MySQL 数据库及服务器环境配置。PDF 本体在解析后不保存，数据库保存选中页的提取文本及校订记录。公开访问只能看到发布的解释、关系与短出处，整页原文需要管理员权限。

## 验证命令

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m reviewer.evaluation --output .evidence/fixture-comparison.json
```

MySQL 测试可以把 `KG_TEST_DB_URL` 指向新建的独立测试库 `knowledge_graph_test`。测试会创建和清理该库中的应用表。浏览器测试使用 Playwright，其入口为 `tests/browser.cjs`，可用 `KG_BROWSER_BASE` 指向独立的演示站点。默认浏览器测试会创建一个测试读者，提供测试用 `KG_BROWSER_ADMIN` 和 `KG_BROWSER_PASSWORD` 后也会验证校订页。截图输出到 `.evidence/screenshots`，设置 `KG_MONOCHROME=1` 可生成黑白版。
