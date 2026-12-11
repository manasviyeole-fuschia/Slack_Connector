
from pathlib import Path
from acf.config import open_target
from acf.testing.contract import record_shapes

# Load the existing Slack sandbox configuration
session = open_target("targets.yaml", "slack-sandbox")

# Use one existing account as a read-only sample
samples = {
    "get_account": {
        "account": "manasviyeole@gmail.com"
    }
}

# Save the record shapes in the project fixtures folder
shapes = record_shapes(session, samples, Path.cwd())

print("\nRecord shapes saved successfully!")
print(shapes)
print("\nFile: fixtures/contract_shapes.json")
