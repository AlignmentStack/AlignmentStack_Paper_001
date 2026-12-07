FROM node:24-slim

WORKDIR /app

# Install dependencies first (cached until package.json / package-lock.json change).
COPY package.json package-lock.json ./
RUN npm ci

COPY . .

EXPOSE 5173
# Dev server. API_TARGET (set in docker-compose.yml) tells the /api proxy where the backend is.
CMD ["npx", "vite", "--host", "0.0.0.0", "--port", "5173"]
