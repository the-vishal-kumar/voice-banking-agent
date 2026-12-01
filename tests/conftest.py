import os

# The web service refuses to start without LiveKit credentials; tests sign and verify with these.
os.environ.setdefault("LIVEKIT_API_KEY", "test-livekit-key")
os.environ.setdefault("LIVEKIT_API_SECRET", "test-livekit-secret-at-least-32-characters")
