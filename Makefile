.PHONY: test evidence audio-fixtures provider-rehearsal voice-rehearsal t09-preflight t09-check-connection t09-live web web-test preview demo demo-capture
test:
	@sh scripts/test

evidence:
	@sh scripts/evidence

audio-fixtures:
	@sh scripts/audio-fixtures

provider-rehearsal:
	@sh scripts/evidence provider

voice-rehearsal:
	@sh scripts/voice-rehearsal

t09-preflight:
	@python3 -m backend.replay.t09 preflight

t09-check-connection:
	@python3 -m backend.replay.t09 check-connection

t09-live:
	@python3 -m backend.replay.t09 live

web:
	@sh scripts/web

web-test:
	@sh scripts/web test

preview: web
	python3 -m http.server 4173 --bind 127.0.0.1 --directory web/dist

demo: web
	@sh scripts/test --serve

demo-capture:
	@sh scripts/web capture
