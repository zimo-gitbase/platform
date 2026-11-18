FROM node:20-alpine
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build
EXPOSE 5173
CMD ["npx", "vite", "preview", "--port", "5173", "--host", "0.0.0.0"]
