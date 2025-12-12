# rag_query_terminal_allergen.py
import os
import json
import google.generativeai as genai
from pymongo import MongoClient
from dotenv import load_dotenv

# 🔑 .env dosyasını yükle
load_dotenv()
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
MONGO_URI = os.getenv("MONGODB_URI")

if not MONGO_URI:
    print("❌ MONGODB_URI .env dosyasında bulunamadı!")
    exit()

# MongoDB Bağlantısı
try:
    client = MongoClient(MONGO_URI)
    db = client["diet_db"]
    collection = db["diet_collection"]
    # Bağlantıyı test et
    client.admin.command('ping')
except Exception as e:
    print(f"❌ MongoDB bağlantı hatası: {e}")
    exit()

# 🧠 Embedding modeli
embed_model = "models/text-embedding-004"

# 📝 Terminalden kullanıcı bilgilerini al
print("🍽️ Diyet AI - Kullanıcı Bilgilerini Girin 🍽️")
age = input("Yaş: ")
gender = input("Cinsiyet (Male/Female): ")
height = input("Boy (cm): ")
weight = input("Kilo (kg): ")
activity_level = input("Aktivite Seviyesi (Sedentary/Lightly Active/Moderately Active/Active/Very Active): ")
goal = input("Hedef (Weight Loss/Weight Gain/Muscle Gain/Maintenance): ")
diet_pref = input("Beslenme tercihi (Omnivore/Vegetarian/Vegan vb.): ")
health_cond = input("Sağlık durumu (Diabetes/Hypertension/None vb.): ")
allergens_input = input("Alerjenleriniz varsa virgülle ayırarak yazın (örn: Dairy, Nuts, Gluten), yoksa boş bırakın: ")
user_allergens = [a.strip().lower() for a in allergens_input.split(",") if a.strip()]

# YENİ: Gün sayısı iste
days_input = input("Kaç günlük plan oluşturulsun? (örn: 1, 3, 7): ")
try:
    num_days = int(days_input)
except:
    num_days = 1

# Kullanıcı sorgusunu oluştur
query = f"{age} yaşında {gender} {height} cm boyunda {weight} kg ağırlığında {activity_level} aktivite seviyesinde {goal} hedefi olan {diet_pref} ve {health_cond} ve {allergens_input} sahip biri için"

print("\n🔍 MongoDB'de benzer profiller aranıyor...")

# 🔍 Sorgu embedding'i oluştur
try:
    embedding_response = genai.embed_content(
        model=embed_model,
        content=query
    )
    query_emb = embedding_response["embedding"]
except Exception as e:
    print(f"❌ Embedding oluşturma hatası: {e}")
    exit()

# 🎯 MongoDB Vector Search
pipeline = [
    {
        "$vectorSearch": {
            "index": "default", # Atlas'ta oluşturduğunuz index adı
            "path": "embedding",
            "queryVector": query_emb,
            "numCandidates": 100,
            "limit": 3
        }
    },
    {
        "$project": {
            "_id": 0,
            "meals": 1,
            "person": 1,
            "score": { "$meta": "vectorSearchScore" }
        }
    }
]

try:
    results = list(collection.aggregate(pipeline))
except Exception as e:
    print(f"❌ MongoDB arama hatası: {e}")
    print("⚠️ İpucu: MongoDB Atlas'ta 'default' adında bir Vector Search Index oluşturduğunuzdan emin olun.")
    exit()

if not results:
    print("⚠️ Hiçbir benzer profil bulunamadı.")
    exit()

# 📦 Benzer kişilerin öğün bilgilerini al ve alerjenleri filtrele
similar_meals = []
for res in results:
    meals = res.get("meals", {})
    filtered_meals = {}
    for meal_type, info in meals.items():
        # Alerjen kontrolü
        allergen_warning = info.get("allergen_warning", "").lower()
        if not any(a in allergen_warning for a in user_allergens):
            filtered_meals[meal_type] = info
    similar_meals.append(filtered_meals)

# Eğer hiçbir öğün kalmadıysa uyar
if all(len(meals) == 0 for meals in similar_meals):
    print("⚠️ Tüm önerilen öğünleriniz alerjenlerinizle çakışıyor. Lütfen alerjenleri kontrol edin veya azaltın.")
    exit()

# 🧾 Prompt
context = ""
for i, meal in enumerate(similar_meals, 1):
    context += f"\n--- Benzer kişi {i} öğünleri ---\n"
    for meal_type, info in meal.items():
        context += f"- {meal_type}: {info['meal_name']} ({info['total_calories']} kcal, {info['total_protein_g']}g protein)\n"

prompt = f"""
Sen uzman bir diyetisyen AI’sın.
Aşağıda benzer kişilerin günlük diyet planları verilmiştir (Referans olarak kullan):

{context}

Bu örnekleri ve kullanıcının özelliklerini dikkate alarak;
{age} yaşında {gender}, {height} cm boyunda, {weight} kg ağırlığında,
{activity_level} aktivite seviyesinde, {goal} hedefi olan, {diet_pref} beslenen ve {health_cond} biri için 
TAM OLARAK {num_days} GÜNLÜK detaylı bir beslenme planı oluştur.

Kurallar:
1. Her gün için 'breakfast', 'lunch', 'dinner', 'snack' öğünlerini içermeli.
2. Alerjenleri KESİNLİKLE içermemeli: {', '.join(user_allergens) if user_allergens else 'Yok'}.
3. JSON formatı dışına çıkma.

Lütfen cevabı SADECE aşağıdaki JSON formatında ver:

{{
  "user_info": {{
    "age": {age},
    "gender": "{gender}",
    "height": {height},
    "weight": {weight},
    "activity_level": "{activity_level}",
    "goal": "{goal}",
    "diet_preference": "{diet_pref}",
    "health_condition": "{health_cond}",
    "duration_days": {num_days}
  }},
  "daily_plans": [
    {{
      "day": 1,
      "meals": [
        {{
          "meal_type": "breakfast",
          "meal_name": "...",
          "ingredients": ["...", "..."],
          "total_calories": 0,
          "total_protein_g": 0,
          "health_benefit_note": "..."
        }},
        {{
          "meal_type": "lunch",
          "meal_name": "...",
          "ingredients": ["...", "..."],
          "total_calories": 0,
          "total_protein_g": 0,
          "health_benefit_note": "..."
        }},
        {{
          "meal_type": "dinner",
          "meal_name": "...",
          "ingredients": ["...", "..."],
          "total_calories": 0,
          "total_protein_g": 0,
          "health_benefit_note": "..."
        }},
        {{
          "meal_type": "snack",
          "meal_name": "...",
          "ingredients": ["...", "..."],
          "total_calories": 0,
          "total_protein_g": 0,
          "health_benefit_note": "..."
        }}
      ],
      "day_summary": {{
        "total_calories": 0,
        "total_protein_g": 0
      }}
    }}
    // ... Diğer günler buraya eklenecek (day: 2, day: 3 vb.)
  ],
  "general_recommendations": [
    "Öneri 1",
    "Öneri 2"
  ],
  "nutritionist_note": "Buraya sadece diyetisyenin göreceği, hastanın durumuyla ilgili teknik ve spesifik bir not yaz. (Örn: İnsülin direnci riski nedeniyle glisemik indeksi düşük tutuldu vb.)"
}}
"""

# 🤖 Gemini LLM çağrısı
print("🤖 Diyet planı oluşturuluyor...")
llm = genai.GenerativeModel("models/gemini-2.5-flash")
response = llm.generate_content(prompt)

# 🖨️ Sonucu yazdır
print("\n🍽️ Önerilen Diyet Planı (JSON):\n")
cleaned_text = response.text.replace("```json", "").replace("```", "").strip()
print(cleaned_text)

# İsteğe bağlı: JSON'ın geçerli olup olmadığını test et
try:
    json_output = json.loads(cleaned_text)
    # Backendci arkadaşın bu json_output değişkenini kullanacak
except json.JSONDecodeError:
    print("\n⚠️ Uyarı: Model tam JSON üretemedi, ham metin yukarıdadır.")
