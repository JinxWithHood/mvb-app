"""Wird von gunicorn von selbst gelesen – auch wenn der Startbefehl bei Render nur "gunicorn backend:app" lautet.
Ohne das gilt der Standard: eine Anfrage nach der anderen und nach 30 Sekunden Abbruch (HTTP 500)."""
workers = 1                 # der Speicher im Arbeitsspeicher (Radar, Linienwege, Störungen) gehört zu EINEM Prozess
worker_class = 'gthread'
threads = 8
timeout = 120
keepalive = 5
