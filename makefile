NAME = bCNC
POT = bCNC/locales/${NAME}.pot
SOURCES =	bCNC/*.py \
		bCNC/controllers/*.py \
		bCNC/fileformats/*.py \
		bCNC/lib/*.py \
		bCNC/plugins/*.py

.PHONY: help pot tags clean upload

help:
	@echo "Targets: pot tags clean upload"

pot: ${POT}

${POT}: ${SOURCES}
	xgettext --from-code=UTF-8 --no-location --keyword=_ --keyword=N_ -d ${NAME} -o $@ $^

tags:
	ctags bCNC/*.py bCNC/controllers/*.py bCNC/fileformats/*.py bCNC/lib/*.py bCNC/plugins/*.py

clean:
	git clean -Xf
	find bCNC tests unittests -type d -name __pycache__ -prune -exec rm -rf {} +
	find bCNC tests unittests \( -name '*.pyc' -o -name '*.pyo' \) -delete

VERSION = $(shell python3 setup.py --version 2>/dev/null | tail -n1)

upload:
	rm -f dist/*
	python3 setup.py sdist
	twine upload dist/*
	git tag ${VERSION}
	git tag -f pypi
	git push -f --tags up
