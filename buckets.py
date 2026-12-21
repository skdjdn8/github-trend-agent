"""分桶映射:7 语言桶 × 4 年龄桶 = 28 桶。分位数只在桶内计算。"""

LANG_BUCKETS = {
    "javascript": "JS/TS", "typescript": "JS/TS",
    "rust": "Rust", "go": "Go", "python": "Python/ML",
    "java": "JVM", "kotlin": "JVM", "scala": "JVM",
    "c": "C/C++/系统", "cpp": "C/C++/系统", "c++": "C/C++/系统",
}

LANG_BUCKET_NAMES = ["JS/TS", "Rust", "Go", "Python/ML", "JVM", "C/C++/系统", "其他"]
AGE_BUCKET_NAMES = ["0-30d", "30-90d", "90-180d", ">=180d"]
ALL_BUCKETS = [(lang, age) for lang in LANG_BUCKET_NAMES for age in AGE_BUCKET_NAMES]


def lang_bucket(lang):
    return LANG_BUCKETS.get((lang or "").lower(), "其他")


def age_bucket(created_at, now):
    d = (now - created_at).days
    return "0-30d" if d <= 30 else "30-90d" if d <= 90 else "90-180d" if d <= 180 else ">=180d"


def bucket_key(lang, created_at, now):
    return (lang_bucket(lang), age_bucket(created_at, now))
