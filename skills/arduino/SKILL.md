---
id: arduino
title: Arduino
triggers: arduino, скетч, микроконтроллер
---
Скетч — это файл Имя.ino в папке Имя. Обязательны setup() и loop(). Плата по умолчанию arduino:avr:uno, её можно сменить в config/cloudecode.json. Ядра и кэш arduino-cli лежат в runtime/arduino-data и cache/arduino-downloads. GUI Arduino IDE не открывается. Компиляция: arduino-cli compile --fqbn arduino:avr:uno.
