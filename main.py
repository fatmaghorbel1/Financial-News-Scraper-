import time
import threading
from datetime import datetime, timedelta
from urllib.parse import quote
import requests
from bs4 import BeautifulSoup
from pyshorteners import Shortener
import os
import feedparser
from langdetect import detect, LangDetectException
import pandas as pd
from pyshorteners.exceptions import BadURLException
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
from fpdf import FPDF
import unicodedata
import concurrent.futures

def sanitize_text(text):
    if isinstance(text, dict):
        text = text.get('title', '')
    text = unicodedata.normalize('NFKD', text).encode('ascii', 'ignore').decode('utf-8', 'ignore')
    return text

class RateLimiter:
    def __init__(self, rate):
        self.interval = 1.0 / rate
        self.lock = threading.Lock()
        self.last_call = time.time()

    def wait(self):
        with self.lock:
            elapsed = time.time() - self.last_call
            wait_time = self.interval - elapsed
            if wait_time > 0:
                time.sleep(wait_time)
            self.last_call = time.time()

def fetch_google_news(company, from_date, to_date, languages, rate_limiter):
    for language in languages:
        query = f"{quote(company)}+({'++'.join(quote(keyword) for keyword in financial_keywords)})"
        if language == 'fr':
            url = f"https://news.google.com/rss/search?q={query}&hl={language}&gl=FR&lr=lang_{language}&lang={language}"
        else:
            url = f"https://news.google.com/rss/search?q={query}&hl={language}&gl={language}&lr=lang_{language}&lang={language}"
        rate_limiter.wait()
        feed = feedparser.parse(url)
        for entry in feed.entries:
            published = entry.get('published_parsed', None)
            if published:
                published_datetime = datetime(*published[:6]).strftime('%Y-%m-%d %H:%M:%S')
                if published_datetime >= from_date:
                    if entry.get('title'):
                        yield entry
        print(f"Fetched {len(feed.entries)} articles for language: {language}")

def fetch_rss_feed(url, from_date, rate_limiter):
    feed = feedparser.parse(url)
    for entry in feed.entries:
        published = entry.get('published_parsed', None)
        if published:
            published_datetime = datetime(*published[:6]).strftime('%Y-%m-%d %H:%M:%S')
            if published_datetime >= from_date:
                if any(keyword in entry.title.lower() or keyword in entry.summary.lower() for keyword in financial_keywords):
                    yield {
                        'title': entry.title,
                        'link': entry.link,
                        'source': url,
                        'publish_date': published_datetime,
                        'summary': entry.summary
                    }
    print(f"Fetched {len(list(feed.entries))} articles from RSS feed: {url}")

def detect_language(text):
    try:
        return detect(text)
    except LangDetectException:
        return None

def analyze_sentiment(text):
    analyzer = SentimentIntensityAnalyzer()
    sentiment_scores = analyzer.polarity_scores(text)
    compound_score = sentiment_scores['compound']
    if compound_score >= 0.05:
        return 'Positive'
    elif compound_score <= -0.05:
        return 'Negative'
    else:
        return 'Neutral'

def hex_to_rgb(hex_value):
    if hex_value[0] == '#':
        hex_value = hex_value[1:]
    return tuple(int(hex_value[i:i+2], 16) for i in (0, 2, 4))


def generate_pdf(company, articles, sentiments):
    # Create the pdfs directory if it doesn't exist
    if not os.path.exists('pdfs'):
        os.makedirs('pdfs')

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Arial", size=12)

    pdf.cell(200, 10, txt=f"Summary for {company}", ln=True, align='C')

    for article, sentiment in zip(articles, sentiments):
        pdf.cell(200, 10, txt=f"Title: {article.get('title', 'No title')}", ln=True)
        pdf.cell(200, 10, txt=f"Link: {article.get('link', 'No link')}", ln=True)
        pdf.cell(200, 10, txt=f"Source: {article.get('source', 'No source')}", ln=True)
        pdf.cell(200, 10, txt=f"Published: {article.get('publish_date', 'No publish date')}", ln=True)
        pdf.cell(200, 10, txt=f"Sentiment: {sentiment}", ln=True)
        pdf.cell(200, 10, txt="", ln=True)  # Add an empty line

    pdf.output(f"pdfs/{company}_summary.pdf")
    return f"pdfs/{company}_summary.pdf"

def get_news_for_company(company, rss_feeds, from_date, to_date, languages, rate_limiter):
    all_articles = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        google_news_futures = [
            executor.submit(fetch_google_news, company['name'], from_date, to_date, languages, rate_limiter)
        ]

        rss_futures = {
            executor.submit(fetch_rss_feed, url, from_date, rate_limiter): source for source, url in rss_feeds.items()
        }

        for future in concurrent.futures.as_completed(google_news_futures):
            try:
                google_news_articles = future.result()
                all_articles.extend(google_news_articles)
            except Exception as e:
                print(f"Error fetching data from Google News: {e}")

        for future in concurrent.futures.as_completed(rss_futures):
            source = rss_futures[future]
            try:
                articles = future.result()
                for article in articles:
                    if company['name'].lower() in article['title'].lower() or company['name'].lower() in article['summary'].lower():
                        all_articles.append({
                            'title': article['title'],
                            'link': article.get('url', article.get('link', '')),
                            'published': article['publish_date'],
                            'source': source,
                            'summary': article['summary']
                        })
            except Exception as e:
                print(f"Error fetching RSS feed from {source}: {e}")

    unique_articles = {f"{article['link']}{article['title']}": article for article in all_articles}.values()

    filtered_articles = []
    for article in unique_articles:
        if 'published' in article and article['published'] >= from_date:
            filtered_articles.append(article)

    filtered_articles.sort(key=lambda x: (str(x.get('published', '')), str(x.get('source', ''))))

    article_data = []
    sentiment_data = {'positive': 0, 'neutral': 0, 'negative': 0}

    sentiment_analyzer = SentimentIntensityAnalyzer()
    for article in filtered_articles:
        text_to_analyze = ' '.join([article.get(field, '') for field in ['title', 'summary']])
        sentiment_scores = sentiment_analyzer.polarity_scores(text_to_analyze)
        sentiment = 'Positive' if sentiment_scores['compound'] >= 0.05 else 'Negative' if sentiment_scores['compound'] <= -0.05 else 'Neutral'
        article['sentiment'] = sentiment
        article_data.append(article)
        sentiment_data[sentiment.lower()] += 1

    total_articles = len(article_data)
    if total_articles != 0:
        sentiment_data['positive'] = round(sentiment_data['positive'] / total_articles * 100, 2)
        sentiment_data['neutral'] = round(sentiment_data['neutral'] / total_articles * 100, 2)
        sentiment_data['negative'] = round(sentiment_data['negative'] / total_articles * 100, 2)
    else:
        print("No articles fetched for the company.")

    return article_data, sentiment_data

companies = [
    {'name': 'Nvidia', 'ticker': 'NVDA'},
    {'name': 'Microsoft', 'ticker': 'MSFT'},
    {'name': 'Focus Corporation', 'ticker': 'FCORP'},
    {'name': 'PwC', 'ticker': 'PWC'},
    {'name': 'Meta', 'ticker': 'META'},
]

rss_feeds = {
    'Bloomberg': 'https://feeds.bloomberg.com/markets/news.rss',
    'Reuters': 'https://ir.thomsonreuters.com/rss/news-releases.xml?items=15',
    'Forbes': 'https://www.forbes.com/real-time/feed/',
    'African Manager': 'https://africanmanager.com/feed/',
    'Business News Tunisia': 'http://www.businessnews.com.tn/rss/actualites.rss',
    'Wall Street Journal': 'https://feeds.a.dj.com/rss/RSSMarketsMain.xml'
}

financial_keywords = [
    'financial', 'stock', 'market', 'investment', 'shares', 'earnings', 'revenue', 'profit', 'loss',
    'economy', 'economic', 'growth', 'stocks', 'equities', 'NASDAQ', 'NYSE', 'balance sheet',
    'financial report', 'quarterly results', 'venture capital', 'funding', 'IPO', 'merger', 'acquisition',
    'GDP', 'inflation', 'unemployment', 'interest rates', 'forex', 'dividend', 'buyback',
    'financier', 'bourse', 'marché', 'investissement', 'actions', 'revenu', 'profit', 'perte',
    'économie', 'croissance', 'titres', 'bilan financier', 'résultats trimestriels', 'capital-risque',
    'financement', 'introduction en bourse', 'fusion', 'acquisition', 'PIB', 'inflation', 'chômage',
    'taux d\'intérêt', 'change', 'dividende', 'rachat d\'actions'
]

to_date = datetime.now()
from_date = (to_date - timedelta(days=180)).strftime('%Y-%m-%d %H:%M:%S')

languages = ['en', 'fr']

rate_limiter = RateLimiter(rate=5)

for company in companies:
    print(f"Fetching news for {company['name']}...")

    articles, sentiments = get_news_for_company(company, rss_feeds, from_date, to_date, languages, rate_limiter)

    articles_df = pd.DataFrame(articles, columns=['title', 'link', 'source', 'publish_date'])
    articles_df.to_csv(f"{company['name']}_articles.csv", index=False)

    sentiments_df = pd.DataFrame(articles, columns=['title', 'link', 'source', 'publish_date', 'sentiment'])
    sentiments_df.to_csv(f"{company['name']}_sentiments.csv", index=False)

    if articles:
        generate_pdf(company['name'], articles, sentiments)

    print(f"Fetched {len(articles)} articles and sentiments for {company['name']}")

print("All companies processed.")
