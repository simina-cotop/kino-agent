User Input: "Sense and Sensibility"
         ↓
    [Step 1: Fuzzy Match]
    Try to find exact/close match in kino.de's current titles
         ↓
    Found? → Yes → Use that title, proceed to scrape
         ↓ No
    [Step 2: TMDb Lookup]
    Query TMDb API with user's input (English title)
         ↓
    Found? → Yes → Get German title from TMDb
         ↓ No → Return error "Movie not found"
    [Step 3: Fuzzy Match German Title]
    Try fuzzy match with the German title from TMDb
         ↓
    Found? → Yes → Use that title, proceed to scrape
         ↓ No → Return error "Movie not in German cinemas"
         ↓
    [Scrape with resolved German title]
