FROM node:20-bookworm-slim

WORKDIR /app

# lock 要在 install 之前进层：`npm install` 只带 package.json 会按 `^` 重新解析，
# 而锁文件要等下面 `COPY . .` 才进来，等于形同虚设。
# 国内 ECS 走 npmmirror，官方源在阿里云内网经常超时（本地开发也是同一条约定）。
COPY package.json package-lock.json ./
ARG NPM_REGISTRY=https://registry.npmjs.org
RUN npm config set registry "${NPM_REGISTRY}" && npm ci

# Next 的 rewrites 在构建期读取 API_ORIGIN；容器里必须指向 backend 服务名。
ARG API_ORIGIN=http://backend:8003
ARG NEXT_PUBLIC_API_ORIGIN=
ENV API_ORIGIN=$API_ORIGIN
ENV NEXT_PUBLIC_API_ORIGIN=$NEXT_PUBLIC_API_ORIGIN

COPY . .
RUN npm run build

ENV PORT=3010
EXPOSE 3010
CMD ["npm", "start", "--", "-p", "3010"]
