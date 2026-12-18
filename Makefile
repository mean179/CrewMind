.PHONY: doctor build init up down status verify test

doctor:
	./bin/crewmind doctor

build:
	./bin/crewmind build

init:
	./bin/crewmind init

up:
	./bin/crewmind up

down:
	./bin/crewmind down

status:
	./bin/crewmind status

verify:
	./bin/crewmind verify

test:
	./bin/crewmind test

