The demo connector's "fixtures" are the fake vendor itself (../fake_vendor.py):
it serves the same response shapes a real identity API would, with paging and 429s.
Real connectors put recorded, scrubbed sandbox responses here as JSON (see connectors/jira/fixtures).
