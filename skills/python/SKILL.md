---
id: python
title: Python
triggers: python, питон, pytest, django, flask
---
Только стандартная библиотека Python 3.12, чтобы проект переносился вместе с папкой. Сторонние пакеты не ставь. Точка входа понятная, ошибки не глуши пустым except. Тест: файл test_*.py, класс unittest.TestCase. Запуск делает оркестратор: compileall, затем unittest discover.
