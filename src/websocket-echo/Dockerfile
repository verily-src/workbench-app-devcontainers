FROM node@sha256:06d7adf3e0ef61a13f1d28682726366f97a15aa1888c934d3ecec86c33918b53

WORKDIR /app
RUN npm install --no-save ws@8
COPY server.js .

EXPOSE 8080
CMD ["node", "server.js"]
