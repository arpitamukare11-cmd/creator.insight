import re
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlparse
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# ============================================================
# CREATOR INSIGHT — public YouTube channel analysis
# ============================================================

st.set_page_config(
    page_title="Creator Insight | YouTube Analytics",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown("""
<style>
:root { color-scheme: dark; }
.stApp {
  background: radial-gradient(circle at 10% 0%, #182b43 0, #101827 38%, #0b1120 100%);
  color: #edf3ff;
}
[data-testid="stHeader"] { background: transparent; }
[data-testid="stSidebar"] {
  background: linear-gradient(180deg, #111c30, #101827);
  border-right: 1px solid #263751;
}
.hero {
  padding: 28px 30px; border-radius: 22px; margin-bottom: 22px;
  background: linear-gradient(115deg, #163d50, #29305b 58%, #482c61);
  border: 1px solid #52658d;
}
.hero h1 { color: white; font-size: 2.3rem; margin: 0; }
.hero p { color: #d5e4ff; margin: 8px 0 0 0; font-size: 1rem; }
.metric-card {
  background: linear-gradient(145deg, #1a2940, #141f33);
  border: 1px solid #2e4564; border-radius: 16px;
  padding: 15px 17px; min-height: 105px;
}
.metric-label { color: #a9bdd8; font-size: .83rem; }
.metric-value { color: #f5f8ff; font-size: 1.65rem; font-weight: 750; margin-top: 5px; }
.metric-note { color: #8fa8c9; font-size: .76rem; margin-top: 3px; }
.section-title { color: #e9f1ff; font-size: 1.25rem; font-weight: 700; margin: 8px 0 12px; }
.small-note { color: #a9bdd8; font-size: .84rem; }
div[data-testid="stTabs"] button { font-weight: 650; }
[data-testid="stPlotlyChart"] { width: 100%; min-width: 0; }
[data-testid="stDataFrame"] { width: 100%; }
.stMarkdown, p, li { overflow-wrap: anywhere; }
.stDownloadButton button, .stButton button {
  border-radius: 10px; font-weight: 650;
}
</style>
""", unsafe_allow_html=True)

st.markdown("""
<div class="hero">
  <h1>📊 CREATOR INSIGHT</h1>
  <p>Understand what performs, what viewers appreciate, what they dislike, and what to create next.</p>
</div>
""", unsafe_allow_html=True)

# ---------- Helpers ----------
def compact(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return "—"
    if n >= 1_000_000_000: return f"{n/1_000_000_000:.2f}B"
    if n >= 1_000_000: return f"{n/1_000_000:.2f}M"
    if n >= 1_000: return f"{n/1_000:.1f}K"
    return f"{int(n):,}"

def safe_int(value):
    try: return int(value or 0)
    except (TypeError, ValueError): return 0

def parse_channel_input(value):
    value = value.strip()
    if not value:
        raise ValueError("Enter a YouTube channel URL or @handle.")
    if value.startswith("@"):
        return "handle", value[1:].split("/")[0]
    if "youtube.com" not in value and "youtu.be" not in value:
        return "handle", value.lstrip("@").split("/")[0]
    path = urlparse(value).path.strip("/")
    parts = path.split("/")
    if parts and parts[0].startswith("@"):
        return "handle", parts[0][1:]
    if len(parts) >= 2 and parts[0] == "channel":
        return "id", parts[1]
    if len(parts) >= 2 and parts[0] in ("c", "user"):
        return "legacy", parts[1]
    raise ValueError("Use a channel URL such as youtube.com/@MrBeast or a /channel/ URL.")

def get_channel(youtube, kind, value):
    if kind == "handle":
        result = youtube.channels().list(part="snippet,statistics,contentDetails", forHandle=value).execute()
    elif kind == "id":
        result = youtube.channels().list(part="snippet,statistics,contentDetails", id=value).execute()
    else:
        search = youtube.search().list(part="snippet", q=value, type="channel", maxResults=1).execute()
        items = search.get("items", [])
        if not items:
            raise ValueError("I couldn't find that channel. Try its @handle or full channel URL.")
        channel_id = items[0]["snippet"]["channelId"]
        result = youtube.channels().list(part="snippet,statistics,contentDetails", id=channel_id).execute()
    items = result.get("items", [])
    if not items:
        raise ValueError("Channel not found. Check the URL or handle and try again.")
    return items[0]

def get_uploads(youtube, playlist_id, limit):
    videos = []
    token = None
    while len(videos) < limit:
        batch = youtube.playlistItems().list(
            part="snippet,contentDetails", playlistId=playlist_id,
            maxResults=min(50, limit-len(videos)), pageToken=token
        ).execute()
        videos.extend(batch.get("items", []))
        token = batch.get("nextPageToken")
        if not token: break
    return videos

def parse_duration(duration):
    # YouTube ISO-8601 duration, e.g. PT1H2M3S
    match = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", duration or "")
    if not match: return 0
    h, m, s = (int(x or 0) for x in match.groups())
    return h*3600 + m*60 + s

def classify_topic(title):
    t = (title or "").lower()
    rules = {
        "Gaming": ["game", "gaming", "minecraft", "roblox", "gta", "fortnite", "gameplay", "valorant"],
        "Technology": ["tech", "iphone", "android", "phone", "laptop", "ai tool", "app", "gadget", "review"],
        "Education": ["how to", "tutorial", "learn", "explained", "study", "tips", "guide", "lesson", "python", "coding"],
        "Entertainment": ["challenge", "reaction", "funny", "comedy", "prank", "vlog", "entertainment"],
        "Lifestyle": ["routine", "day in my life", "fashion", "beauty", "makeup", "skincare", "fitness", "travel"],
        "Food": ["food", "recipe", "cook", "cooking", "restaurant", "eat", "taste test"],
        "Music": ["music", "song", "cover", "official video", "lyrics", "singing"],
        "Sports": ["football", "cricket", "basketball", "match", "training", "workout", "sport"],
        "Business & Finance": ["business", "money", "invest", "trading", "finance", "stock", "entrepreneur"],
    }
    scores = {category: sum(1 for word in words if word in t) for category, words in rules.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else "Other / Mixed"

POSITIVE = {
    "love", "loved", "amazing", "awesome", "great", "good", "best", "helpful", "beautiful",
    "perfect", "excellent", "thanks", "thank", "inspiring", "enjoy", "enjoyed", "useful",
    "interesting", "brilliant", "wow", "🔥", "❤️", "😍", "😊", "👏", "fantastic", "super"
}
NEGATIVE = {
    "hate", "bad", "worst", "boring", "fake", "terrible", "awful", "dislike", "disappointed",
    "waste", "misleading", "annoying", "poor", "wrong", "problem", "confusing", "overrated",
    "clickbait", "👎", "😡", "🤮"
}
REQUEST_PATTERNS = [
    r"\bplease make\b", r"\bcan you make\b", r"\bmake a video\b", r"\bdo a video\b",
    r"\bplease do\b", r"\bwant a video\b", r"\bnext video\b", r"\bpart 2\b",
    r"\bmore videos about\b", r"\bcover .* next\b", r"\brequest\b", r"\bplease explain\b"
]

def sentiment(text):
    words = re.findall(r"[\w']+|[🔥❤️😍😊👏👎😡🤮]", (text or "").lower())
    pos = sum(w in POSITIVE for w in words)
    neg = sum(w in NEGATIVE for w in words)
    if pos > neg: return "Positive"
    if neg > pos: return "Negative"
    return "Neutral"

def comment_is_request(text):
    t = (text or "").lower()
    return any(re.search(p, t) for p in REQUEST_PATTERNS)

def fetch_video_details(youtube, video_ids):
    all_items = []
    for start in range(0, len(video_ids), 50):
        ids = video_ids[start:start+50]
        if ids:
            response = youtube.videos().list(part="snippet,statistics,contentDetails", id=",".join(ids)).execute()
            all_items.extend(response.get("items", []))
    return all_items

def fetch_comments(youtube, video_id, max_comments):
    result, token = [], None
    try:
        while len(result) < max_comments:
            response = youtube.commentThreads().list(
                part="snippet", videoId=video_id, maxResults=min(100, max_comments-len(result)),
                pageToken=token, textFormat="plainText", order="relevance"
            ).execute()
            for item in response.get("items", []):
                c = item["snippet"]["topLevelComment"]["snippet"]
                result.append({
                    "comment": c.get("textDisplay", ""),
                    "likes": safe_int(c.get("likeCount")),
                    "published_at": c.get("publishedAt", ""),
                })
            token = response.get("nextPageToken")
            if not token: break
    except HttpError:
        return result
    return result

def render_chart(fig, min_height=430):
    """Consistent, responsive Plotly layout so labels and legends stay visible."""
    current_height = fig.layout.height or min_height
    fig.update_layout(
        template="plotly_dark",
        autosize=True,
        height=max(current_height, min_height),
        margin=dict(l=65, r=35, t=75, b=95),
        font=dict(size=13),
        title=dict(x=0.02, xanchor="left", y=0.98),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0),
        hoverlabel=dict(font_size=13),
    )
    fig.update_xaxes(automargin=True, title_standoff=14, tickfont=dict(size=11))
    fig.update_yaxes(automargin=True, title_standoff=14, tickfont=dict(size=11))
    st.plotly_chart(fig, use_container_width=True, config={"responsive": True, "displayModeBar": True})

def metric_card(label, value, note=""):
    st.markdown(
        f'<div class="metric-card"><div class="metric-label">{label}</div>'
        f'<div class="metric-value">{value}</div><div class="metric-note">{note}</div></div>',
        unsafe_allow_html=True
    )

# ---------- Sidebar ----------
with st.sidebar:
    st.markdown("## ⚙️ Analysis settings")
    channel_url = st.text_input("YouTube channel URL or @handle", placeholder="https://www.youtube.com/@channel")
    sample_size = st.select_slider("Videos to analyse", options=[10, 20, 30, 40, 50], value=30)
    comments_per_video = st.select_slider("Comments per video", options=[10, 20, 30, 50], value=20)
    analyse = st.button("🚀 Analyse channel", type="primary", use_container_width=True)
    st.markdown("---")
    st.caption("Uses public YouTube data. Private creator analytics are not included.")
    st.caption("Keep your API key in .streamlit/secrets.toml. Never publish it in GitHub.")

if "analysis_data" not in st.session_state:
    st.session_state.analysis_data = None

if analyse:
    try:
        api_key = st.secrets.get("YOUTUBE_API_KEY", "")
        if not api_key or api_key == "YOUR_REAL_API_KEY":
            st.error("YouTube API key missing. Add it to .streamlit/secrets.toml before analysing.")
            st.stop()
        kind, value = parse_channel_input(channel_url)
        youtube = build("youtube", "v3", developerKey=api_key, cache_discovery=False)
        with st.spinner("Finding the channel and collecting public video data..."):
            channel = get_channel(youtube, kind, value)
            uploads_id = channel["contentDetails"]["relatedPlaylists"]["uploads"]
            upload_items = get_uploads(youtube, uploads_id, sample_size)
            video_ids = [x.get("contentDetails", {}).get("videoId") for x in upload_items]
            video_ids = [x for x in video_ids if x]
            details = fetch_video_details(youtube, video_ids)
        if not details:
            st.error("No public videos were found for this channel.")
            st.stop()

        rows = []
        for v in details:
            sn, stats, cd = v.get("snippet", {}), v.get("statistics", {}), v.get("contentDetails", {})
            duration = parse_duration(cd.get("duration", ""))
            published = pd.to_datetime(sn.get("publishedAt"), utc=True, errors="coerce")
            views, likes, comments = safe_int(stats.get("viewCount")), safe_int(stats.get("likeCount")), safe_int(stats.get("commentCount"))
            rows.append({
                "video_id": v["id"], "title": sn.get("title", "Untitled"),
                "published": published, "views": views, "likes": likes, "comments_count": comments,
                "duration_seconds": duration, "format": "Short-form (duration estimate)" if 0 < duration <= 180 else "Long-form",
                "topic": classify_topic(sn.get("title", "")),
                "engagement_rate": ((likes+comments)/views*100) if views else 0,
                "like_rate": (likes/views*100) if views else 0,
                "comment_rate": (comments/views*100) if views else 0,
                "url": f"https://www.youtube.com/watch?v={v['id']}"
            })
        df = pd.DataFrame(rows).sort_values("published", ascending=False)
        df["published_date"] = df["published"].dt.date
        df["month"] = df["published"].dt.to_period("M").astype(str)
        df["age_days"] = ((pd.Timestamp.now(tz="UTC") - df["published"]).dt.total_seconds()/86400).clip(lower=1)
        df["views_per_day"] = df["views"] / df["age_days"]

        channel_sn = channel.get("snippet", {})
        channel_stats = channel.get("statistics", {})
        channel_info = {
            "name": channel_sn.get("title", "YouTube Channel"),
            "channel_id": channel.get("id"),
            "subscribers": safe_int(channel_stats.get("subscriberCount")),
            "total_views": safe_int(channel_stats.get("viewCount")),
            "total_videos": safe_int(channel_stats.get("videoCount")),
            "country": channel_sn.get("country", "Not publicly listed"),
            "created": channel_sn.get("publishedAt", "")[:10],
        }
        st.session_state.analysis_data = {"df": df, "channel": channel_info, "youtube": youtube,
                                          "comments_per_video": comments_per_video}
        st.success(f"Collected {len(df)} public videos from {channel_info['name']}.")

    except ValueError as e:
        st.error(str(e))
    except HttpError as e:
        st.error("YouTube API returned an error. Check that YouTube Data API v3 is enabled and your API key is valid.")
        st.caption(str(e))
    except Exception as e:
        st.error(f"Something went wrong: {e}")

data = st.session_state.analysis_data

if data is None:
    st.markdown("### Start an analysis")
    st.write("Enter any public YouTube channel URL or @handle in the left panel, then click **Analyse channel**.")
    st.info("This app deliberately does not display the channel description. It focuses on measurable performance, video topics, and audience feedback.")
    st.markdown("#### What the report includes")
    st.markdown("""
    - **Channel overview:** public channel statistics and recent upload activity.
    - **Page analysis:** consistency, views per upload, growth signals, and performance compared with the channel's own sample.
    - **Content intelligence:** topic groups, frequently posted topics, strongest topics, and Shorts vs long-form comparison.
    - **Comment intelligence:** positive, negative, and neutral reactions, plus recurring viewer requests.
    - **Recommendations:** evidence-based next-video ideas based on the sampled uploads and comments.
    - **Exports:** video data, comment data, and a written report.
    """)
    st.stop()

df = data["df"].copy()
channel = data["channel"]

# ---------- Comments: fetch only when requested ----------
if "comments_df" not in st.session_state:
    st.session_state.comments_df = None
if "comments_channel_id" not in st.session_state:
    st.session_state.comments_channel_id = None

# ---------- Header and tabs ----------
st.markdown(f"## {channel['name']}")
st.caption(f"Channel created: {channel['created']}  •  Country: {channel['country']}  •  Analysed {len(df)} recent public videos")
tabs = st.tabs(["🏠 Overview", "🔎 Page Analysis", "🎬 Content Intelligence", "📈 Video Performance", "💬 Audience & Comments", "💡 Recommendations", "⬇️ Export"])

# ---------- Overview ----------
with tabs[0]:
    st.markdown('<div class="section-title">Channel snapshot</div>', unsafe_allow_html=True)
    c1,c2,c3,c4 = st.columns(4)
    with c1: metric_card("Subscribers", compact(channel["subscribers"]), "Public count; may be hidden by some channels")
    with c2: metric_card("Lifetime channel views", compact(channel["total_views"]), "Public channel statistic")
    with c3: metric_card("Videos published", compact(channel["total_videos"]), "Public channel statistic")
    with c4: metric_card("Sample average views", compact(df["views"].mean()), f"From {len(df)} recent videos")
    st.markdown("")
    left,right = st.columns(2)
    with left:
        st.markdown("**Recent video views**")
        chart = df.sort_values("published").tail(20)
        fig = px.bar(chart, x="title", y="views", color="format", title="Views by recent upload")
        fig.update_layout(template="plotly_dark", xaxis_tickangle=-45, height=390, margin=dict(l=10,r=10,t=50,b=120))
        render_chart(fig)
    with right:
        st.markdown("**Upload activity over time**")
        monthly = df.groupby("month", as_index=False).size().rename(columns={"size":"uploads"})
        fig = px.line(monthly, x="month", y="uploads", markers=True, title="Videos uploaded per month")
        fig.update_layout(template="plotly_dark", height=390)
        render_chart(fig)
    st.markdown("**Top 5 videos in the analysed sample**")
    top = df.nlargest(5, "views")[["title","published_date","format","topic","views","likes","comments_count","engagement_rate","url"]]
    top["views"] = top["views"].map(compact)
    top["engagement_rate"] = top["engagement_rate"].map(lambda x: f"{x:.2f}%")
    st.dataframe(top, use_container_width=True, hide_index=True)

# ---------- Page analysis ----------
with tabs[1]:
    st.markdown('<div class="section-title">Page analysis — channel activity and performance signals</div>', unsafe_allow_html=True)
    avg_views = df["views"].mean()
    median_views = df["views"].median()
    avg_eng = df["engagement_rate"].mean()
    monthly = df.groupby("month").agg(uploads=("video_id","count"), avg_views=("views","mean")).reset_index()
    active_months = len(monthly)
    uploads_per_month = len(df)/max(active_months,1)
    c1,c2,c3,c4 = st.columns(4)
    with c1: metric_card("Avg views / video", compact(avg_views), "Sample mean")
    with c2: metric_card("Median views", compact(median_views), "Less affected by viral outliers")
    with c3: metric_card("Avg engagement", f"{avg_eng:.2f}%", "Likes + comments ÷ views")
    with c4: metric_card("Uploads / active month", f"{uploads_per_month:.1f}", "Within sampled upload period")
    st.markdown("**Upload consistency**")
    fig = px.bar(monthly, x="month", y="uploads", text="uploads", title="How regularly the channel uploads")
    fig.update_layout(template="plotly_dark", height=350)
    render_chart(fig)
    st.markdown("**Views and engagement distribution**")
    a,b = st.columns(2)
    with a:
        fig = px.histogram(df, x="views", nbins=15, title="Distribution of video views")
        fig.update_layout(template="plotly_dark", height=330)
        render_chart(fig)
    with b:
        fig = px.box(df, x="format", y="engagement_rate", color="format", title="Engagement by video format")
        fig.update_layout(template="plotly_dark", height=330, yaxis_title="Engagement rate (%)")
        render_chart(fig)
    best = df.loc[df["views"].idxmax()]
    st.success(f"Best performer in this sample: **{best['title']}** — {compact(best['views'])} views.")
    st.caption("This is a sample-based public-data analysis, not private YouTube Studio analytics. It cannot see impressions, watch time, retention, revenue, or audience demographics.")

# ---------- Content intelligence ----------
with tabs[2]:
    st.markdown('<div class="section-title">Content intelligence — what this creator posts and what performs</div>', unsafe_allow_html=True)
    topic_counts = df.groupby("topic").agg(
        videos=("video_id","count"), avg_views=("views","mean"), median_views=("views","median"),
        total_views=("views","sum"), avg_engagement=("engagement_rate","mean")
    ).reset_index().sort_values("videos", ascending=False)
    most_posted = topic_counts.iloc[0]
    best_topic = topic_counts.sort_values("avg_views", ascending=False).iloc[0]
    x,y,z = st.columns(3)
    with x: metric_card("Most-posted topic", most_posted["topic"], f"{int(most_posted['videos'])} videos in sample")
    with y: metric_card("Highest avg-view topic", best_topic["topic"], f"{compact(best_topic['avg_views'])} avg views")
    with z: metric_card("Topics detected", str(topic_counts.shape[0]), "Estimated from video titles")
    left,right = st.columns(2)
    with left:
        fig = px.bar(topic_counts.sort_values("videos", ascending=True), x="videos", y="topic", orientation="h",
                     title="What type of videos are posted most?")
        fig.update_layout(template="plotly_dark", height=390)
        render_chart(fig)
    with right:
        fig = px.bar(topic_counts.sort_values("avg_views", ascending=True), x="avg_views", y="topic", orientation="h",
                     title="Which topics get the highest average views?")
        fig.update_layout(template="plotly_dark", height=390)
        render_chart(fig)
    st.markdown("**Topic performance table**")
    st.dataframe(topic_counts.rename(columns={"topic":"Topic","videos":"Videos","avg_views":"Average views","median_views":"Median views","total_views":"Total views","avg_engagement":"Avg engagement (%)"}).round(2), use_container_width=True, hide_index=True)
    st.markdown("**Short-form vs long-form**")
    formats = df.groupby("format").agg(videos=("video_id","count"), avg_views=("views","mean"),
        median_views=("views","median"), avg_engagement=("engagement_rate","mean"),
        avg_likes=("likes","mean"), avg_comments=("comments_count","mean")).reset_index()
    f1,f2 = st.columns(2)
    with f1:
        fig = px.bar(formats, x="format", y="avg_views", color="format", title="Average views by format")
        fig.update_layout(template="plotly_dark", height=340)
        render_chart(fig)
    with f2:
        fig = px.bar(formats, x="format", y="avg_engagement", color="format", title="Average engagement by format")
        fig.update_layout(template="plotly_dark", height=340, yaxis_title="Engagement rate (%)")
        render_chart(fig)
    st.dataframe(formats.rename(columns={"format":"Format", "videos":"Videos", "avg_views":"Average views", "median_views":"Median views", "avg_engagement":"Average engagement (%)", "avg_likes":"Average likes", "avg_comments":"Average comments"}).round(2), use_container_width=True, hide_index=True)
    # Highlight topics with the weakest average reach, not only the strongest.
    st.markdown("**Topics with the lowest average views**")
    lowest_topics = topic_counts.sort_values("avg_views", ascending=True).head(5)
    fig = px.bar(lowest_topics, x="avg_views", y="topic", orientation="h", text_auto=".2s",
                 title="Content categories with the lowest average views")
    fig.update_layout(height=460, xaxis_title="Average views", yaxis_title="Video category")
    render_chart(fig, min_height=460)
    st.dataframe(lowest_topics[["topic", "videos", "avg_views", "median_views", "avg_engagement"]].rename(
        columns={"topic":"Category", "videos":"Videos", "avg_views":"Average views", "median_views":"Median views", "avg_engagement":"Average engagement (%)"}
    ).round(2), use_container_width=True, hide_index=True)
    st.caption("Topic detection is estimated from title keywords. Short-form classification is also estimated from duration because the public YouTube Data API does not expose a reliable Shorts flag or video aspect ratio. A video of 3 minutes or less is not guaranteed to be a Short.")

# ---------- Video performance ----------
with tabs[3]:
    st.markdown('<div class="section-title">Video performance — compare reach and interaction</div>', unsafe_allow_html=True)
    a,b,c = st.columns(3)
    with a: metric_card("Total views in sample", compact(df["views"].sum()), "Sum of sampled video views")
    with b: metric_card("Total likes in sample", compact(df["likes"].sum()), "Public like counts")
    with c: metric_card("Total comments in sample", compact(df["comments_count"].sum()), "Public comment counts")
    fig = px.scatter(df, x="views", y="engagement_rate", size="likes", color="topic",
                     hover_name="title", hover_data=["format","comments_count"],
                     title="Reach vs engagement — each dot is a video")
    fig.update_layout(template="plotly_dark", height=470, yaxis_title="Engagement rate (%)")
    render_chart(fig)
    top_col, low_col = st.columns(2)
    with top_col:
        st.markdown("**Top 10 by views**")
        st.dataframe(df.nlargest(10,"views")[["title","format","topic","views","likes","comments_count","engagement_rate"]].round(2), use_container_width=True, hide_index=True)
    with low_col:
        st.markdown("**Lowest 10 by views**")
        st.dataframe(df.nsmallest(10,"views")[["title","format","topic","views","likes","comments_count","engagement_rate"]].round(2), use_container_width=True, hide_index=True)
    st.markdown("**All sampled videos**")
    st.dataframe(df[["title","published_date","format","topic","views","likes","comments_count","engagement_rate","url"]].round(2), use_container_width=True, hide_index=True)

# ---------- Audience & comments ----------
with tabs[4]:
    st.markdown('<div class="section-title">Audience intelligence — what viewers appreciate, dislike, and request</div>', unsafe_allow_html=True)
    st.info("Click below to collect public comments from up to 15 recent videos. The dashboard then analyses sentiment for each individual video and compares feedback by category and format. Some videos have comments disabled, and YouTube may limit comment access.")
    if st.button("💬 Analyse audience comments", type="primary"):
        youtube = data["youtube"]
        comment_rows = []
        progress = st.progress(0)
        status = st.empty()
        for i, row in enumerate(df.head( min(15, len(df)) ).itertuples(index=False), start=1):
            status.write(f"Reading comments from video {i} of {min(15, len(df))}...")
            fetched = fetch_comments(youtube, row.video_id, data["comments_per_video"])
            for c in fetched:
                comment_rows.append({
                    "video_title": row.title, "video_id": row.video_id, "format": row.format,
                    "topic": row.topic, "comment": c["comment"], "likes_on_comment": c["likes"],
                    "published_at": c["published_at"], "sentiment": sentiment(c["comment"]),
                    "is_request": comment_is_request(c["comment"]),
                })
            progress.progress(i/min(15,len(df)))
        st.session_state.comments_df = pd.DataFrame(comment_rows)
        st.session_state.comments_channel_id = channel["channel_id"]
        status.write(f"Collected {len(comment_rows)} comments.")
    cdf = st.session_state.comments_df
    if cdf is not None and not cdf.empty and st.session_state.comments_channel_id == channel["channel_id"]:
        sentiment_counts = cdf["sentiment"].value_counts().reindex(["Positive","Neutral","Negative"], fill_value=0).reset_index()
        sentiment_counts.columns = ["Sentiment","Comments"]
        total = len(cdf)
        positive_pct = (cdf["sentiment"].eq("Positive").mean()*100)
        negative_pct = (cdf["sentiment"].eq("Negative").mean()*100)
        a,b,c,d = st.columns(4)
        with a: metric_card("Comments analysed", compact(total), "Public top-level comments")
        with b: metric_card("Positive", f"{positive_pct:.1f}%", f"{int((cdf.sentiment=='Positive').sum())} comments")
        with c: metric_card("Negative", f"{negative_pct:.1f}%", f"{int((cdf.sentiment=='Negative').sum())} comments")
        with d: metric_card("Requests detected", str(int(cdf["is_request"].sum())), "Keyword-pattern estimate")
        left,right = st.columns(2)
        with left:
            fig = px.pie(sentiment_counts, names="Sentiment", values="Comments", hole=.48, title="Overall audience sentiment")
            fig.update_layout(template="plotly_dark", height=370)
            render_chart(fig)
        with right:
            by_topic = cdf.groupby(["topic","sentiment"]).size().reset_index(name="comments")
            fig = px.bar(by_topic, x="topic", y="comments", color="sentiment", barmode="group",
                         title="Positive / neutral / negative comments by topic")
            fig.update_layout(template="plotly_dark", height=370, xaxis_tickangle=-30)
            render_chart(fig)
        st.markdown("**Which video types receive more positive or negative comments?**")
        by_format = cdf.groupby(["format","sentiment"]).size().reset_index(name="comments")
        fig = px.bar(by_format, x="format", y="comments", color="sentiment", barmode="group",
                     title="Comment sentiment by video format")
        fig.update_layout(template="plotly_dark", height=350)
        render_chart(fig)

        st.markdown("### Video-by-video comment quality")
        st.write("This compares the comments collected for each video, so you can see which individual uploads received the strongest positive or negative response.")
        per_video = cdf.groupby(["video_title", "video_id", "format", "topic"]).agg(
            comments_analysed=("comment", "count"),
            positive_comments=("sentiment", lambda s: int((s == "Positive").sum())),
            neutral_comments=("sentiment", lambda s: int((s == "Neutral").sum())),
            negative_comments=("sentiment", lambda s: int((s == "Negative").sum())),
            comment_likes=("likes_on_comment", "sum"),
        ).reset_index()
        per_video["positive_pct"] = per_video["positive_comments"] / per_video["comments_analysed"].clip(lower=1) * 100
        per_video["negative_pct"] = per_video["negative_comments"] / per_video["comments_analysed"].clip(lower=1) * 100
        per_video["net_positive_pct"] = per_video["positive_pct"] - per_video["negative_pct"]
        per_video = per_video.sort_values("net_positive_pct", ascending=False)
        if not per_video.empty:
            pos_video = per_video.iloc[0]
            neg_video = per_video.sort_values("net_positive_pct").iloc[0]
            pc1, pc2 = st.columns(2)
            with pc1:
                metric_card("Most positive response", str(pos_video["video_title"])[:48], f"{pos_video['positive_pct']:.1f}% positive of {int(pos_video['comments_analysed'])} comments")
            with pc2:
                metric_card("Most negative response", str(neg_video["video_title"])[:48], f"{neg_video['negative_pct']:.1f}% negative of {int(neg_video['comments_analysed'])} comments")
            chart_video = per_video.sort_values("positive_pct", ascending=True).tail(15)
            fig = px.bar(chart_video, x="positive_pct", y="video_title", orientation="h", color="negative_pct",
                         hover_data=["comments_analysed", "positive_comments", "negative_comments", "topic", "format"],
                         title="Positive comment share by individual video", color_continuous_scale="RdYlGn")
            fig.update_layout(height=max(480, 32 * len(chart_video)), xaxis_title="Positive comments (%)", yaxis_title="Video")
            render_chart(fig, min_height=480)
            st.markdown("**Full per-video feedback table**")
            view_table = per_video.rename(columns={
                "video_title":"Video", "format":"Format", "topic":"Category", "comments_analysed":"Comments analysed",
                "positive_comments":"Positive", "neutral_comments":"Neutral", "negative_comments":"Negative",
                "positive_pct":"Positive (%)", "negative_pct":"Negative (%)", "net_positive_pct":"Net positive score", "comment_likes":"Likes on comments"
            })
            st.dataframe(view_table[["Video", "Format", "Category", "Comments analysed", "Positive", "Neutral", "Negative", "Positive (%)", "Negative (%)", "Net positive score", "Likes on comments"]].round(1), use_container_width=True, hide_index=True)
            st.markdown("**Videos receiving the most negative feedback**")
            st.dataframe(view_table.sort_values("Negative (%)", ascending=False)[["Video", "Format", "Category", "Comments analysed", "Positive (%)", "Negative (%)"]].head(10).round(1), use_container_width=True, hide_index=True)

        st.markdown("**Audience requests and suggestions**")
        requests = cdf[cdf["is_request"]].copy()
        if not requests.empty:
            st.dataframe(requests[["video_title","topic","sentiment","comment","likes_on_comment"]].sort_values("likes_on_comment", ascending=False), use_container_width=True, hide_index=True)
        else:
            st.write("No clear request phrases were detected in this sample. This does not mean viewers have no suggestions.")
        st.markdown("**Most-liked comments**")
        st.dataframe(cdf.nlargest(15,"likes_on_comment")[["video_title","topic","sentiment","likes_on_comment","comment"]], use_container_width=True, hide_index=True)
        st.download_button("⬇️ Download comment analysis CSV", cdf.to_csv(index=False).encode("utf-8"), "creator_insight_comments.csv", "text/csv")
    elif cdf is not None:
        st.warning("No comments were available for the selected sample, or comments are disabled.")

# ---------- Recommendations ----------
with tabs[5]:
    st.markdown('<div class="section-title">Creator strategy — what to make next</div>', unsafe_allow_html=True)
    topic_perf = df.groupby("topic").agg(videos=("video_id","count"), avg_views=("views","mean"),
        avg_engagement=("engagement_rate","mean")).reset_index()
    topic_perf = topic_perf[topic_perf["videos"] >= 1]
    best_views = topic_perf.sort_values("avg_views", ascending=False).iloc[0]
    most_common = topic_perf.sort_values("videos", ascending=False).iloc[0]
    best_eng = topic_perf.sort_values("avg_engagement", ascending=False).iloc[0]
    st.markdown(f"**1. Test more of the strongest-view topic:** {best_views['topic']} has the highest average views in this sample ({compact(best_views['avg_views'])}).")
    st.markdown(f"**2. Review the channel's core format:** {most_common['topic']} is the most frequently posted topic. Compare its average views with less-used topics before increasing its share.")
    st.markdown(f"**3. Engagement opportunity:** {best_eng['topic']} has the highest average engagement rate ({best_eng['avg_engagement']:.2f}%). Consider testing a follow-up in this area.")
    fmt_perf = df.groupby("format").agg(avg_views=("views","mean"), avg_engagement=("engagement_rate","mean"), videos=("video_id","count")).reset_index()
    if len(fmt_perf) > 1:
        best_format = fmt_perf.sort_values("avg_views", ascending=False).iloc[0]
        st.markdown(f"**4. Format experiment:** {best_format['format']} leads on average views in this sample. Test a small series in this format and compare results.")
    cdf = st.session_state.comments_df
    if cdf is not None and not cdf.empty and st.session_state.comments_channel_id == channel["channel_id"]:
        reqs = cdf[cdf["is_request"]]
        if not reqs.empty:
            st.markdown("**5. Turn viewer requests into experiments:**")
            for _, r in reqs.nlargest(5, "likes_on_comment").iterrows():
                st.write(f"- {r['comment'][:240]} *(from: {r['video_title']})*")
        neg_topics = cdf[cdf["sentiment"]=="Negative"].groupby("topic").size().sort_values(ascending=False)
        if not neg_topics.empty:
            st.markdown(f"**6. Investigate feedback:** {neg_topics.index[0]} has the most negative comments in the analysed sample. Read the comments to understand the reason before changing the content.")
        pos_topics = cdf[cdf["sentiment"]=="Positive"].groupby("topic").size().sort_values(ascending=False)
        if not pos_topics.empty:
            st.markdown(f"**7. Repeat what viewers appreciate:** {pos_topics.index[0]} has the most positive comments in the analysed sample. Look for common elements to retain.")
    else:
        st.markdown("**5. Audience feedback:** Open the Audience & Comments tab and click **Analyse audience comments** to include viewer praise, criticism, and requests in this section.")
    st.warning("These are data-based suggestions, not guarantees of future views. Topic labels and comment sentiment/request detection are automated estimates using title keywords and simple language patterns.")

# ---------- Export ----------
with tabs[6]:
    st.markdown('<div class="section-title">Download your creator report</div>', unsafe_allow_html=True)
    export_df = df.copy()
    export_df["published"] = export_df["published"].astype(str)
    st.download_button("⬇️ Download video analysis (CSV)", export_df.to_csv(index=False).encode("utf-8"), "creator_insight_videos.csv", "text/csv")
    cdf = st.session_state.comments_df
    if cdf is not None and not cdf.empty and st.session_state.comments_channel_id == channel["channel_id"]:
        st.download_button("⬇️ Download audience comments (CSV)", cdf.to_csv(index=False).encode("utf-8"), "creator_insight_comments.csv", "text/csv")
    topic_summary = df.groupby("topic").agg(videos=("video_id","count"), avg_views=("views","mean"), avg_engagement=("engagement_rate","mean")).sort_values("avg_views", ascending=False)
    lines = [
        f"CREATOR INSIGHT REPORT — {channel['name']}",
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        f"Videos analysed: {len(df)}",
        f"Subscribers: {channel['subscribers']:,}",
        f"Channel total views: {channel['total_views']:,}",
        f"Average views per sampled video: {df['views'].mean():,.0f}",
        f"Average engagement rate: {df['engagement_rate'].mean():.2f}%",
        "",
        "TOPICS (estimated from video titles):",
    ]
    for topic, r in topic_summary.iterrows():
        lines.append(f"- {topic}: {int(r['videos'])} videos; {r['avg_views']:,.0f} average views; {r['avg_engagement']:.2f}% average engagement")
    lines += ["", "LOWEST-VIEWED TOPICS:"]
    for _, r in topic_summary.sort_values("avg_views", ascending=True).head(5).iterrows():
        lines.append(f"- {r.name}: {r['avg_views']:,.0f} average views")
    lines += ["", "LIMITATIONS:", "Uses public YouTube Data API information only. Does not include private watch time, impressions, audience retention, revenue, or demographics.", "Topic classification, duration-based Shorts estimate, and comment sentiment/request detection are estimates. Comment sentiment is a simple keyword-based signal, not a human-quality or AI language judgement."]
    st.download_button("⬇️ Download written summary (TXT)", "\n".join(lines).encode("utf-8"), "creator_insight_report.txt", "text/plain")

st.markdown("---")
st.caption("Creator Insight • Public-data analysis • No channel description is collected or displayed")
