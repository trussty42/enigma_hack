# Корневой сертификат для GigaChat

`russian_trusted_root_ca.pem` — публичный **Russian Trusted Root CA** (Минцифры), которым подписаны сертификаты
`ngw.devices.sberbank.ru` и API GigaChat. Взят из пакета `gpt2giga` 0.3.2 (PyPI).

- Subject: `C=RU, O=The Ministry of Digital Development and Communications, CN=Russian Trusted Root CA`
- Срок действия: 01.03.2022 — 27.02.2032
- SHA-256: `D2:6D:2D:02:31:B7:C3:9F:92:CC:73:85:12:BA:54:10:35:19:E4:40:5D:68:B5:BD:70:3E:97:88:CA:8E:CF:31`
  (сверьте с сертификатом на https://www.gosuslugi.ru/crt)

Использование в Python: `requests.post(..., verify="certs/russian_trusted_root_ca.pem")`.
Проверку TLS (`verify=False`, `curl -k`) не отключаем.
