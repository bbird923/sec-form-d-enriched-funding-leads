# 官方 Apify Python 3.13 轻量运行时镜像（纯异步 HTTP + XML + DNS，0 浏览器，512 MB 内存稳定运行）
FROM apify/actor-python:3.13

# 优先复制依赖清单以充分利用 Docker 构建缓存
COPY requirements.txt ./

# 安装生产依赖
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# 复制全部源码与配置
COPY . ./

# 预编译校验语法完整性
RUN python -m compileall -q src

# 默认入口命令
CMD ["python", "-m", "src"]
