import json
import os
import time
import google.generativeai as genai
from pymongo import MongoClient
from dotenv import load_dotenv
from tqdm import tqdm

# .env yükle
load_dotenv()

# API Ayarları
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
MONGO_URI = os.getenv("MONGODB_URI")

if not MONGO_URI:
    print("❌ MONGODB_URI .env dosyasında bulunamadı!")
    exit()

# MongoDB Bağlantısı
try:
    client = MongoClient(MONGO_URI)
    # Bağlantıyı test et
    client.admin.command('ping')
    print("✅ MongoDB bağlantısı başarılı!")
except Exception as e:
    print(f"❌ MongoDB bağlantı hatası: {e}")
    exit()

db = client["diet_db"]  # Veritabanı adı
collection = db["diet_collection"] # Koleksiyon adı

# Koleksiyonu temizle (İsteğe bağlı: her çalıştırmada sıfırdan başlamak için)
# collection.delete_many({}) 

DATA_PATH = "diet_data.jsonl"

if not os.path.exists(DATA_PATH):
    print(f"❌ {DATA_PATH} bulunamadı!")
    exit()

print("🚀 MongoDB'ye veri yükleme işlemi başladı...")

documents = []

with open(DATA_PATH, "r", encoding="utf-8") as f:
    lines = f.readlines()
    
    for line in tqdm(lines, desc="Veriler işleniyor"):
        item = json.loads(line)
        person = item.get("person", "")
        meals = item.get("meals", "")
        
        # RAG için kullanılacak metin
        text_content = f"Kişi Bilgileri: {person}\nÖğünler: {meals}"
        
        try:
            # Embedding oluştur
            result = genai.embed_content(
                model="models/text-embedding-004",
                content=text_content
            )
            embedding = result["embedding"]
            
            # MongoDB dokümanı hazırla
            doc = {
                "person": person,
                "meals": meals,
                "text": text_content,
                "embedding": embedding
            }
            documents.append(doc)
            
            # Rate limit'e takılmamak için kısa bekleme
            time.sleep(0.5)
            
        except Exception as e:
            print(f"⚠️ Hata oluştu: {e}")

if documents:
    collection.insert_many(documents)
    print(f"✅ Toplam {len(documents)} veri MongoDB'ye yüklendi!")
else:
    print("❌ Yüklenecek veri bulunamadı.")
