import datetime, pathlib

path = pathlib.Path(__file__).with_name("topics.txt")
topics = [l.strip() for l in path.read_text(encoding="utf-8").splitlines()
          if l.strip() and not l.strip().startswith("#")]
t = datetime.datetime.now(datetime.timezone.utc)
print(topics[(t.toordinal() * 2 + t.hour // 12) % len(topics)])
