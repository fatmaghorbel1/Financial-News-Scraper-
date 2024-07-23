from flask import Flask, render_template, request, send_from_directory, jsonify, url_for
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

rss_urls = [
     'https://feeds.bloomberg.com/markets/news.rss',
     'https://ir.thomsonreuters.com/rss/news-releases.xml?items=15',
   'https://www.forbes.com/real-time/feed/',
     'https://africanmanager.com/feed/',
    'http://www.businessnews.com.tn/rss/actualites.rss',
     'https://feeds.a.dj.com/rss/RSSMarketsMain.xml'
]

languages = ['en', 'fr']  # Add more languages if needed
financial_keywords = ['revenue', 'profit', 'loss', 'earnings', 'financial', 'investment', 'stock', 'market', 'shares']
rate_limiter = RateLimiter(rate=1)
from_date = (datetime.now() - timedelta(days=182)).strftime('%Y-%m-%d %H:%M:%S')
to_date = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

def fetch_google_news(company, from_date, to_date, languages, rate_limiter):
    articles = []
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
                if from_date <= published_datetime <= to_date:
                    if entry.get('title') and company.lower() in entry.get('title').lower():
                        articles.append(entry)
        print(f"Fetched {len(feed.entries)} articles for language: {language}")
    return articles

def fetch_rss_feed(url, company, from_date, rate_limiter):
    articles = []
    feed = feedparser.parse(url)
    for entry in feed.entries:
        published = entry.get('published_parsed', None)
        if published:
            published_datetime = datetime(*published[:6]).strftime('%Y-%m-%d %H:%M:%S')
            if from_date <= published_datetime <= to_date:
                if any(keyword in entry.title.lower() or keyword in entry.summary.lower() for keyword in financial_keywords):
                    if company.lower() in entry.title.lower() or company.lower() in entry.summary.lower():
                        articles.append({
                            'title': entry.title,
                            'link': entry.link,
                            'source': url,
                            'publish_date': published_datetime,
                            'summary': entry.summary
                        })
    print(f"Fetched {len(list(feed.entries))} articles from RSS feed: {url}")
    return articles

def detect_language(text):
    try:
        return detect(text)
    except LangDetectException:
        return None

def analyze_sentiment(text):
    analyzer = SentimentIntensityAnalyzer()
    sentiment_scores = analyzer.polarity_scores(text)
    compound_score = sentiment_scores['compound']
    if compound_score >= 0.1:
        return 'Positive'
    elif compound_score <= -0.1:
        return 'Negative'
    else:
        return 'Neutral'

def hex_to_rgb(hex_value):
    if hex_value[0] == '#':
        hex_value = hex_value[1:]
    return tuple(int(hex_value[i:i + 2], 16) for i in (0, 2, 4))

def generate_pdf(articles, company_name, sentiments):
    print("Generating PDF...")
    print(f"Number of articles: {len(articles)}")
    if articles:
        pdf = FPDF(orientation='L', unit='mm', format='A4')
        pdf.add_page()
        pdf.set_text_color(*hex_to_rgb('#000000'))
        pdf.set_font("Arial", size=24, style='B')
        pdf.cell(0, 10, txt=sanitize_text(f"{company_name} Financial News Summary"), ln=True, align="C")
        pdf.ln(10)
        pdf.set_text_color(*hex_to_rgb('#000000'))
        pdf.set_font("Arial", size=15, style='B')
        pdf.cell(297, 10, txt=sanitize_text(f"Total articles analyzed: {len(articles)}"), ln=True, align="C")
        pdf.cell(297, 10, txt=sanitize_text(f"Positive articles: {sentiments['positive']:.2f}%"), ln=True, align="C")
        pdf.cell(297, 10, txt=sanitize_text(f"Neutral articles: {sentiments['neutral']:.2f}%"), ln=True, align="C")
        pdf.cell(297, 10, txt=sanitize_text(f"Negative articles: {sentiments['negative']:.2f}%"), ln=True, align="C")
        if sentiments['average_score'] >= 0.25:
            conclusion = "Overall Positive Sentiment"
        elif sentiments['average_score'] <= -0.25:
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
        pdf_output_path = os.path.join(app.config['UPLOAD_FOLDER'], f"{company_name}_summary.pdf")
        pdf.output(pdf_output_path)
        print(f"PDF generated at: {pdf_output_path}")
        return pdf_output_path
    else:
        print("No articles to generate PDF.")
        return None

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/search', methods=['POST'])
def search():
    data = request.get_json()
    company_name = data.get('company_name')
    if not company_name:
        return jsonify({'error': 'Company name is required.'}), 400

    new_company = SearchedCompany(company_name=company_name)
    db.session.add(new_company)
    db.session.commit()

    articles = []
    sentiments = {
        'positive': 0,
        'neutral': 0,
        'negative': 0,
        'average_score': 0
    }

    with concurrent.futures.ThreadPoolExecutor() as executor:
        futures = [executor.submit(fetch_google_news, company_name, from_date, to_date, languages, rate_limiter)]
        for url in rss_urls:
            futures.append(executor.submit(fetch_rss_feed, url, company_name, from_date, rate_limiter))

        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            if isinstance(result, list):
                articles.extend(result)

    print(f"Total articles fetched: {len(articles)}")

    for article in articles:
        article['sentiment'] = analyze_sentiment(sanitize_text(article.get('summary', '')))
        if article['sentiment'] == 'Positive':
            sentiments['positive'] += 1
        elif article['sentiment'] == 'Neutral':
            sentiments['neutral'] += 1
        else:
            sentiments['negative'] += 1

    total_articles = len(articles)
    if total_articles > 0:
        sentiments['positive'] = (sentiments['positive'] / total_articles) * 100
        sentiments['neutral'] = (sentiments['neutral'] / total_articles) * 100
        sentiments['negative'] = (sentiments['negative'] / total_articles) * 100
        sentiments['average_score'] = sum(
            SentimentIntensityAnalyzer().polarity_scores(sanitize_text(article.get('summary', '')))['compound']
            for article in articles
        ) / total_articles

    pdf_file_path = generate_pdf(articles, company_name, sentiments)

    if pdf_file_path:
        pdf_filename = os.path.basename(pdf_file_path)
        pdf_link = url_for('download_pdf', filename=pdf_filename)
        return jsonify({'pdf_link': pdf_link})

    return jsonify({'error': 'No articles found or PDF generation failed.'}), 404

@app.route('/pdfs/<filename>')
def download_pdf(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

if __name__ == '__main__':
    if not os.path.exists(app.config['UPLOAD_FOLDER']):
        os.makedirs(app.config['UPLOAD_FOLDER'])
    db.create_all()
    app.run(debug=True)
