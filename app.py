from flask import Flask, render_template, request, send_from_directory
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime, timedelta
import os
import time
import threading
from urllib.parse import quote
import feedparser
from langdetect import detect, LangDetectException
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
from fpdf import FPDF
import unicodedata
import concurrent.futures
from pyshorteners import Shortener
from pyshorteners.exceptions import BadURLException

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///scraping.db'
app.config['UPLOAD_FOLDER'] = 'pdfs'
db = SQLAlchemy(app)

class SearchedCompany(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    company_name = db.Column(db.String(100), nullable=False)
    search_date = db.Column(db.DateTime, default=datetime.utcnow)

    def __repr__(self):
        return f'<SearchedCompany {self.company_name}>'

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
    total_sentiment_score = sentiments['positive'] - sentiments['negative']
    if articles:
        average_sentiment_score = total_sentiment_score / len(articles)
        pdf = FPDF(orientation='L', unit='mm', format='A4')
        pdf.add_page()
        pdf.set_text_color(*hex_to_rgb('#000000'))
        pdf.set_font("Arial", size=24, style='B')
        pdf.cell(0, 10, txt=sanitize_text(f"{company} Financial News Summary"), ln=True, align="C")
        pdf.ln(10)
        pdf.set_text_color(*hex_to_rgb('#000000'))
        pdf.set_font("Arial", size=15, style='B')
        pdf.cell(297, 10, txt=sanitize_text(f"Total articles analyzed: {len(articles)}"), ln=True, align="C")
        pdf.cell(297, 10, txt=sanitize_text(f"Positive articles: {sentiments['positive']}%"), ln=True, align="C")
        pdf.cell(297, 10, txt=sanitize_text(f"Neutral articles: {sentiments['neutral']}%"), ln=True, align="C")
        pdf.cell(297, 10, txt=sanitize_text(f"Negative articles: {sentiments['negative']}%"), ln=True, align="C")
        if average_sentiment_score >= 0.25:
            conclusion = "Overall Positive Sentiment"
        elif average_sentiment_score <= -0.25:
            conclusion = "Overall Negative Sentiment"
        else:
            conclusion = "Neutral Sentiment"
        pdf.cell(297, 10, txt=sanitize_text(f"Conclusion: {conclusion}"), ln=True, align="C")
        pdf.ln(10)
        pdf.set_fill_color(*hex_to_rgb('#E6E6E6'))
        pdf.set_text_color(*hex_to_rgb('#000000'))
        pdf.set_font("Arial", size=12, style='B')
        col_width = [70, 170, 57]
        th = pdf.font_size + 4
        pdf.cell(col_width[0], th, txt="Title", border=1, ln=False, align='C', fill=True)
        pdf.cell(col_width[1], th, txt="Shortened Link", border=1, ln=False, align='C', fill=True)
        pdf.cell(col_width[2], th, txt="Sentiment", border=1, ln=True, align='C', fill=True)
        pdf.set_text_color(*hex_to_rgb('#000000'))
        pdf.set_font("Arial", size=12)
        th = 6
        shortener = Shortener()
        for article in articles:
            pdf.cell(col_width[0], th, txt=sanitize_text(article['title']), border=1, ln=False)
            try:
                link_text = shortener.tinyurl.short(article['link'])
            except BadURLException:
                link_text = "Invalid URL"
            pdf.cell(col_width[1], th, txt=sanitize_text(link_text), border=1, ln=False)
            if article['sentiment'] == 'Positive':
                pdf.set_text_color(*hex_to_rgb('#008000'))
            elif article['sentiment'] == 'Neutral':
                pdf.set_text_color(*hex_to_rgb('#000000'))
            else:
                pdf.set_text_color(*hex_to_rgb('#FF0000'))
            pdf.cell(col_width[2], th, txt=sanitize_text(article['sentiment']), border=1, ln=True)
        pdf_output_path = os.path.join(app.config['UPLOAD_FOLDER'], f"{company}_summary.pdf")
        pdf.output(pdf_output_path)
        return pdf_output_path
    else:
        print("No articles to generate PDF.")
        return None

def get_news_for_company(company_name):
    articles = []
    sentiments = {'positive': 0, 'neutral': 0, 'negative': 0}
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
        google_news_future = executor.submit(fetch_google_news, company_name, from_date, to_date, languages, rate_limiter)
        rss_feeds_future = {executor.submit(fetch_rss_feed, url, from_date, rate_limiter): source for source, url in rss_feeds.items()}
        for article in google_news_future.result():
            articles.append(article)
        for future in concurrent.futures.as_completed(rss_feeds_future):
            source = rss_feeds_future[future]
            for article in future.result():
                articles.append({
                    'title': article['title'],
                    'link': article['link'],
                    'source': source,
                    'publish_date': article['publish_date'],
                    'summary': article['summary']
                })
    unique_articles = {f"{article['link']}{article['title']}": article for article in articles}.values()
    filtered_articles = []
    for article in unique_articles:
        if 'publish_date' in article:
            if article['publish_date'] >= from_date:
                filtered_articles.append(article)
    filtered_articles.sort(key=lambda x: (str(x.get('publish_date', '')), str(x.get('source', ''))))
    article_data = []
    for article in filtered_articles:
        text_to_analyze = f"{article['title']} {article['summary']}"
        sentiment = analyze_sentiment(text_to_analyze)
        if sentiment == 'Positive':
            sentiments['positive'] += 1
        elif sentiment == 'Neutral':
            sentiments['neutral'] += 1
        elif sentiment == 'Negative':
            sentiments['negative'] += 1
        article_data.append({
            'title': article['title'],
            'link': article['link'],
            'source': article['source'],
            'publish_date': article['publish_date'],
            'summary': article['summary'],
            'sentiment': sentiment
        })
    total_articles = len(article_data)
    if total_articles > 0:
        sentiments['positive'] = (sentiments['positive'] / total_articles) * 100
        sentiments['neutral'] = (sentiments['neutral'] / total_articles) * 100
        sentiments['negative'] = (sentiments['negative'] / total_articles) * 100
    pdf_path = generate_pdf(company_name, article_data, sentiments)
    return article_data, sentiments, pdf_path

financial_keywords = [
    "financial", "finance", "stocks", "shares", "market", "investment",
    "investor", "earnings", "revenue", "profit", "loss", "growth", "decline",
    "forecast", "dividend", "trading", "portfolio", "equity", "debt"
]

rss_feeds = {
    "Bloomberg": "https://feeds.bloomberg.com/markets/news.rss",
    "Wall Street Journal": "https://feeds.a.dj.com/rss/RSSMarketsMain.xml",
    "Thomson Reuters": "https://ir.thomsonreuters.com/rss/news-releases.xml?items=15",
    "AfricanManager": "https://africanmanager.com/feed/",
    "Forbes": "https://www.forbes.com/real-time/feed/",
    "BusinessNews": "http://www.businessnews.com.tn/rss/actualites.rss"
}

languages = ['en', 'fr']

rate_limiter = RateLimiter(rate=1)

current_date = datetime.now()
from_date = (current_date - timedelta(days=90)).strftime('%Y-%m-%d %H:%M:%S')
to_date = current_date.strftime('%Y-%m-%d %H:%M:%S')

@app.route('/')
def home():
    return render_template('index.html')

@app.route('/search', methods=['POST'])
def search():
    try:
        company_name = request.form.get('company')
        print(f"Received company_name: {company_name}")  # Debug print
        if not company_name:
            raise ValueError("Company name is required.")

        articles, sentiments, pdf_path = get_news_for_company(company_name)

        # Save the searched company to the database
        searched_company = SearchedCompany(company_name=company_name)
        db.session.add(searched_company)
        db.session.commit()

        if pdf_path and os.path.exists(pdf_path):
            return send_from_directory(directory='pdfs', path=os.path.basename(pdf_path), as_attachment=True)
        else:
            return {"error": "No PDF generated."}, 404
    except Exception as e:
        print(f"Error during search: {e}")
        return {"error": str(e)}, 400


if __name__ == '__main__':
    if not os.path.exists(app.config['UPLOAD_FOLDER']):
        os.makedirs(app.config['UPLOAD_FOLDER'])
    with app.app_context():
        db.create_all()
    app.run(debug=False)
