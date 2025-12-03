from flask import Flask, render_template, request, send_from_directory, jsonify, url_for
from flask_migrate import Migrate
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
import matplotlib.pyplot as plt
import io
import base64
from collections import Counter
from wordcloud import WordCloud

app = Flask(__name__)
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///scraping.db'
app.config['UPLOAD_FOLDER'] = 'pdfs'
db = SQLAlchemy(app)
migrate = Migrate(app, db)

class SearchedCompany(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    company_name = db.Column(db.String(100), nullable=False)
    search_date = db.Column(db.DateTime, default=datetime.utcnow)
    positive = db.Column(db.Float, default=0.0)
    neutral = db.Column(db.Float, default=0.0)
    negative = db.Column(db.Float, default=0.0)
    average_score = db.Column(db.Float, default=0.0)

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

languages = ['en', 'fr']
financial_keywords = ['revenue', 'profit', 'loss', 'earnings', 'financial', 'investment', 'stock', 'market', 'shares']
rate_limiter = RateLimiter(rate=1)
from_date = (datetime.now() - timedelta(days=190)).strftime('%Y-%m-%d %H:%M:%S')
to_date = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

def fetch_google_news(company, from_date, to_date, languages, rate_limiter):
    articles = []
    for language in languages:
        query = f"{quote(company)}+({'++'.join(quote(keyword) for keyword in financial_keywords)})"
        url = f"https://news.google.com/rss/search?q={query}&hl={language}&gl={language}&lr=lang_{language}&lang={language}"
        rate_limiter.wait()
        feed = feedparser.parse(url)
        for entry in feed.entries:
            published = entry.get('published_parsed', None)
            if published:
                published_datetime = datetime(*published[:6]).strftime('%Y-%m-%d %H:%M:%S')
                if from_date <= published_datetime <= to_date:
                    if company.lower() in entry.get('title', '').lower():
                        articles.append(entry)
        print(f"Fetched {len(feed.entries)} articles for language: {language}")
    return articles

def fetch_rss_feed(url, company, from_date, rate_limiter):
    articles = []
    rate_limiter.wait()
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
    print(f"Fetched {len(feed.entries)} articles from RSS feed: {url}")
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
    """Fixed PDF generation with better error handling and no URL shortening"""
    print("Generating PDF...")
    print(f"Number of articles: {len(articles)}")

    average_score = sentiments.get('average_score', 0)
    total_articles = len(articles)

    if articles:
        pdf = FPDF(orientation='L', unit='mm', format='A4')
        pdf.add_page()

        # Title
        pdf.set_text_color(0, 0, 0)
        pdf.set_font("Arial", size=24, style='B')
        pdf.cell(0, 10, txt=sanitize_text(f"{company_name} Financial News Summary"), ln=True, align="C")
        pdf.ln(10)

        # Statistics
        pdf.set_font("Arial", size=15, style='B')
        pdf.cell(297, 10, txt=sanitize_text(f"Total articles analyzed: {total_articles}"), ln=True, align="C")

        positive_percentage = (sentiments.get('positive', 0) / total_articles) * 100
        neutral_percentage = (sentiments.get('neutral', 0) / total_articles) * 100
        negative_percentage = (sentiments.get('negative', 0) / total_articles) * 100

        pdf.cell(297, 10, txt=sanitize_text(f"Positive articles: {positive_percentage:.2f}%"), ln=True, align="C")
        pdf.cell(297, 10, txt=sanitize_text(f"Neutral articles: {neutral_percentage:.2f}%"), ln=True, align="C")
        pdf.cell(297, 10, txt=sanitize_text(f"Negative articles: {negative_percentage:.2f}%"), ln=True, align="C")

        # Conclusion
        if average_score >= 0.25:
            conclusion = "Overall Positive Sentiment"
        elif average_score <= -0.25:
            conclusion = "Overall Negative Sentiment"
        else:
            conclusion = "Neutral Sentiment"

        pdf.cell(297, 10, txt=sanitize_text(f"Conclusion: {conclusion}"), ln=True, align="C")
        pdf.ln(10)

        # Table header
        pdf.set_fill_color(230, 230, 230)
        pdf.set_text_color(0, 0, 0)
        pdf.set_font("Arial", size=12, style='B')
        col_width = [90, 150, 57]
        th = pdf.font_size + 4
        pdf.cell(col_width[0], th, txt="Title", border=1, ln=False, align='C', fill=True)
        pdf.cell(col_width[1], th, txt="Link", border=1, ln=False, align='C', fill=True)
        pdf.cell(col_width[2], th, txt="Sentiment", border=1, ln=True, align='C', fill=True)

        # Table rows
        pdf.set_font("Arial", size=10)
        th = 8

        for article in articles:
            # Title - truncate if too long
            title = sanitize_text(article['title'])
            if len(title) > 50:
                title = title[:47] + "..."
            pdf.cell(col_width[0], th, txt=title, border=1, ln=False)

            # Link - use original link without shortening
            link = article.get('link', 'N/A')
            # Truncate link if too long
            if len(link) > 80:
                link = link[:77] + "..."
            pdf.cell(col_width[1], th, txt=sanitize_text(link), border=1, ln=False)

            # Sentiment with color
            sentiment_color = {
                'Positive': (0, 128, 0),
                'Neutral': (0, 0, 0),
                'Negative': (255, 0, 0)
            }.get(article['sentiment'], (0, 0, 0))

            pdf.set_text_color(*sentiment_color)
            pdf.cell(col_width[2], th, txt=sanitize_text(article['sentiment']), border=1, ln=True)
            pdf.set_text_color(0, 0, 0)  # Reset color

        # Save PDF
        pdf_output_path = os.path.join(app.config['UPLOAD_FOLDER'], f"{company_name}_summary.pdf")
        pdf.output(pdf_output_path)
        print(f"PDF generated at: {pdf_output_path}")
        return pdf_output_path
    else:
        print("No articles to generate PDF.")
        return None


def generate_sentiment_pie_chart(sentiments):
    print("Generating Sentiment Pie Chart...")
    labels = ['Positive', 'Neutral', 'Negative']
    sizes = [sentiments['positive'], sentiments['neutral'], sentiments['negative']]
    colors = ['#008000', '#000000', '#FF0000']

    fig, ax = plt.subplots()
    ax.pie(sizes, labels=labels, colors=colors, autopct='%1.1f%%', startangle=90)
    ax.axis('equal')

    img = io.BytesIO()
    plt.savefig(img, format='png')
    img.seek(0)

    img_base64 = base64.b64encode(img.getvalue()).decode('utf-8')
    plt.close(fig)

    return img_base64

@app.route('/search', methods=['POST'])
def search():
    data = request.json
    company_name = data.get('company_name')
    if not company_name:
        return jsonify({'error': 'Company name is required'}), 400

    company_name = company_name.strip()
    if len(company_name) < 3:
        return jsonify({'error': 'Company name must be at least 3 characters long'}), 400

    company = SearchedCompany.query.filter_by(company_name=company_name).first()
    if company:
        db.session.delete(company)
        db.session.commit()

    articles = []
    with concurrent.futures.ThreadPoolExecutor() as executor:
        future_to_rss = {executor.submit(fetch_rss_feed, url, company_name, from_date, rate_limiter): url for url in rss_urls}
        future_to_google_news = executor.submit(fetch_google_news, company_name, from_date, to_date, languages, rate_limiter)

        for future in concurrent.futures.as_completed(future_to_rss):
            url = future_to_rss[future]
            try:
                rss_articles = future.result()
                articles.extend(rss_articles)
            except Exception as e:
                print(f"Error fetching from RSS feed {url}: {e}")

        try:
            google_news_articles = future_to_google_news.result()
            articles.extend(google_news_articles)
        except Exception as e:
            print(f"Error fetching from Google News: {e}")

    if not articles:
        return jsonify({'error': 'No articles found for the company'}), 404

    sentiments = {'positive': 0, 'neutral': 0, 'negative': 0}
    total_score = 0.0
    num_articles = len(articles)

    for article in articles:
        text = f"{article.get('title', '')} {article.get('summary', '')}"
        sentiment = analyze_sentiment(text)
        sentiments[sentiment.lower()] += 1
        total_score += SentimentIntensityAnalyzer().polarity_scores(text)['compound']
        article['sentiment'] = sentiment

    avg_score = total_score / num_articles if num_articles > 0 else 0.0

    company = SearchedCompany(company_name=company_name, positive=sentiments['positive'], neutral=sentiments['neutral'],
                              negative=sentiments['negative'], average_score=avg_score)
    db.session.add(company)
    db.session.commit()

    pdf_link = generate_pdf(articles, company_name, sentiments)
    return jsonify({'pdf_link': url_for('download_pdf', filename=f"{company_name}_summary.pdf")})

@app.route('/download/<filename>')
def download_pdf(filename):
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)

@app.route('/graph-data')
def graph_data():
    companies = SearchedCompany.query.order_by(SearchedCompany.search_date.desc()).limit(5).all()
    total_articles = [company.positive + company.neutral + company.negative for company in companies]
    sentiment_trend = "Positive" if sum(company.average_score for company in companies) / len(companies) >= 0.25 else "Neutral" if sum(company.average_score for company in companies) / len(companies) <= -0.25 else "Neutral"
    most_recent_search_date = companies[0].search_date.strftime('%Y-%m-%d %H:%M:%S') if companies else 'N/A'

    # Generate word cloud data
    all_titles = " ".join([company.company_name for company in companies])
    wordcloud = WordCloud(width=800, height=400, background_color='white').generate(all_titles)
    wordcloud_img = io.BytesIO()
    plt.imshow(wordcloud, interpolation='bilinear')
    plt.axis('off')
    plt.savefig(wordcloud_img, format='png')
    wordcloud_img.seek(0)
    wordcloud_base64 = base64.b64encode(wordcloud_img.getvalue()).decode('utf-8')

    data = {
        'total_articles': total_articles,
        'sentiments': {
            'Positive': [company.positive for company in companies],
            'Neutral': [company.neutral for company in companies],
            'Negative': [company.negative for company in companies]
        },
        'labels': [company.company_name for company in companies],
        'sentiment_trend': sentiment_trend,
        'most_recent_search_date': most_recent_search_date,
        'wordcloud': wordcloud_base64
    }
    return jsonify(data)



@app.route('/sentiment-pie-chart')
def sentiment_pie_chart():
    companies = SearchedCompany.query.order_by(SearchedCompany.search_date.desc()).limit(5).all()
    sentiments = {'positive': 0, 'neutral': 0, 'negative': 0}

    for company in companies:
        sentiments['positive'] += company.positive
        sentiments['neutral'] += company.neutral
        sentiments['negative'] += company.negative

    return jsonify(sentiments)








@app.route('/')
def index():
    return render_template('index.html')

if __name__ == "__main__":
    app.run(debug=True)
