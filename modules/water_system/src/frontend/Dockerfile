FROM node:20-alpine

WORKDIR /app

RUN apk update && apk upgrade --no-cache
RUN npm install -g pnpm

COPY frontend/package*.json ./
COPY frontend/pnpm-lock.yaml ./
RUN pnpm install

COPY frontend/ .

EXPOSE 5173

CMD ["pnpm", "run", "dev"]
