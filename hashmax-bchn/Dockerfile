# syntax=docker/dockerfile:1.7
FROM node:22-alpine
WORKDIR /app
COPY hashmax-bchn/package.json ./
RUN npm install --omit=dev
COPY hashmax-bchn/src/ ./src/
COPY hashmax-bchn/tsconfig.json ./
RUN mkdir -p /state
EXPOSE 3334 21003
CMD ["npm", "start"]
