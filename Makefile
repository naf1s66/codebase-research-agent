.PHONY: install check test lint format migrate runserver

install:
	python -m pip install -r requirements.txt

check:
	python manage.py check

test:
	python -m pytest

lint:
	python -m ruff check .

format:
	python -m ruff format .

migrate:
	python manage.py migrate

runserver:
	python manage.py runserver
