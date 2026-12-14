# Kuratierte, geprüfte RSS-Feeds für den Anhak-Katalog in der Verwaltung.
# Format: Rubrik -> Liste von (Anzeigename, Feed-URL)
# Alle URLs wurden vor Aufnahme stichprobenartig gegengeprüft (Stand: 2026).

CURATED_FEEDS = {
    "Politik": [
        ("Tagesschau", "https://www.tagesschau.de/xml/rss2"),
        ("n-tv Politik", "https://www.n-tv.de/politik/rss"),
        ("BBC World News (EN)", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ],
    "Wirtschaft": [
        ("Handelsblatt Finanzen", "https://www.handelsblatt.com/contentexport/feed/finanzen"),
        ("WirtschaftsWoche", "https://www.wiwo.de/contentexport/feed/rss/schlagzeilen"),
        ("Manager Magazin", "https://www.manager-magazin.de/news/index.rss"),
        ("Capital", "https://www.capital.de/rss"),
    ],
    "Technik": [
        ("Heise Online", "https://www.heise.de/newsticker/heise.rdf"),
        ("Golem", "https://rss.golem.de/rss.php?feed=RSS2.0"),
        ("Handelsblatt Technologie", "https://www.handelsblatt.com/contentexport/feed/technologie"),
        ("Hacker News – Frontpage (EN)", "https://hnrss.org/frontpage"),
        ("Ars Technica (EN)", "https://arstechnica.com/feed/"),
        ("The Verge (EN)", "https://www.theverge.com/rss/index.xml"),
        ("Wired (EN)", "https://www.wired.com/feed/rss"),
    ],
    "Sport": [
        ("Sport Bild", "https://sportbild.bild.de/feed/sportbild-home.xml"),
    ],
    "Überregional": [
        ("Zeit Online", "https://newsfeed.zeit.de/index"),
        ("Süddeutsche Zeitung", "https://rss.sueddeutsche.de/rss/Alles"),
    ],
    "Comedy": [
        ("Der Postillon", "https://feeds.feedburner.com/blogspot/rkEL"),
    ],
}
