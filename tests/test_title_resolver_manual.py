import os
import sys

from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()


# Add parent directory to path so we can import from project root
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from title_resolver import TitleResolver

resolver = TitleResolver()

# Test fuzzy matching
titles = ["Sinn und Sinnlichkeit", "Avatar", "Inception"]
result = resolver._fuzzy_match("Sinn und Sinlichkeit", titles)  # typo
print(f"Fuzzy match: {result}")  # Should print "Sinn und Sinnlichkeit"

# Test TMDb lookup
german_title = resolver._lookup_tmdb("Sense and Sensibility")
print(f"TMDb lookup: {german_title}")  # Should print German title

# Test full resolution
try:
    resolved = resolver.resolve_title("Sense and Sensibility", titles)
    print(f"Resolved: {resolved}")
except ValueError as e:
    print(f"Error: {e}")
