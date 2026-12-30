# the digger: one Python file and its list of topics, nothing installed on top
FROM python:3.13-alpine
LABEL app=veraldar-dig
COPY dig.py topics.json /app/
USER 4310:4310
ENTRYPOINT ["python3", "-B", "/app/dig.py"]
CMD ["run"]
