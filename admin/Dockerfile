FROM node:20-alpine AS builder
WORKDIR /app
COPY package*.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginx:1.27-alpine
COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=builder /app/dist /usr/share/nginx/html

ENV API_UPSTREAM_URL=http://api:5000
ENV API_UPSTREAM_HOST=api:5000

RUN chown -R nginx:nginx /var/cache/nginx /usr/share/nginx/html /etc/nginx/conf.d /etc/nginx/templates \
    && chmod -R 755 /usr/share/nginx/html \
    && sed -i -E -e 's|^pid[[:space:]]+/[^;]+;|pid /tmp/nginx.pid;|' \
                 -e '/^user /d' \
                 /etc/nginx/nginx.conf

USER nginx
EXPOSE 8080
CMD ["nginx", "-g", "daemon off;"]
