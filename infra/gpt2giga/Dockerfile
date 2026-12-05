# OpenAI-совместимый прокси к GigaChat (ai-forever/gpt2giga). Сам получает и обновляет токен,
# содержит корневой сертификат Минцифры. Ключ авторизации приходит из .env (GIGACHAT_CREDENTIALS).
FROM python:3.12-slim
RUN pip install --no-cache-dir gpt2giga==0.3.2
EXPOSE 8090
CMD ["gpt2giga"]
