from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from typing import List, Optional
import os
import json
import google.generativeai as genai
from pymongo import MongoClient
from dotenv import load_dotenv
import certifi

# 1. Ayarlar ve Bağlantılar
load_dotenv()
app = FastAPI(title="Diet AI API", docs_url="/docs", redoc_url="/redoc")

genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
MONGO_URI = os.getenv("MONGODB_URI")

# Ana Sayfa Endpoint'i (Health Check)
@app.get("/")
def read_root():
    return {"message": "Diet AI API is active! Go to /docs for usage."}

# MongoDB Bağlantısı (Global olarak bir kere bağlanır)
try:
    # SSL hatası için certifi kullanıyoruz
    client = MongoClient(MONGO_URI, tlsCAFile=certifi.where())
    db = client["diet_db"]
    collection = db["diet_collection"]
    client.admin.command('ping')
    print("✅ MongoDB Bağlantısı Başarılı!")
except Exception as e:
    print(f"❌ MongoDB Hatası: {e}")

# 2. Veri Modelleri (Backendcinin sana göndereceği veri tipi)
class UserRequest(BaseModel):
    age: int
    gender: str
    height: float
    weight: float
    activity_level: str
    goal: str
    diet_preference: str
    health_condition: str
    allergens: Optional[List[str]] = []
    days: int = 1

# 3. API Endpoint'i (Backendcinin istek atacağı adres)
@app.post("/generate-diet-plan")
async def generate_diet(request: UserRequest):
    
    # Kullanıcı bilgilerini stringe çevir (Prompt için)
    user_allergens_str = ", ".join(request.allergens) if request.allergens else "Yok"
    
    query = f"{request.age} yaşında {request.gender} {request.height} cm boyunda {request.weight} kg ağırlığında {request.activity_level} aktivite seviyesinde {request.goal} hedefi olan {request.diet_preference} ve {request.health_condition} ve {user_allergens_str} sahip biri için"

    # Embedding oluştur
    try:
        embed_model = "models/text-embedding-004"
        embedding_response = genai.embed_content(model=embed_model, content=query)
        query_emb = embedding_response["embedding"]
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Embedding hatası: {str(e)}")

    # MongoDB Vector Search
    pipeline = [
        {
            "$vectorSearch": {
                "index": "default",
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
    
    results = list(collection.aggregate(pipeline))
    
    if not results:
        raise HTTPException(status_code=404, detail="Benzer profil bulunamadı.")

    # Benzer yemekleri hazırla
    similar_meals = []
    user_allergens_lower = [a.lower() for a in request.allergens] if request.allergens else []
    
    for res in results:
        meals = res.get("meals", {})
        filtered_meals = {}
        for meal_type, info in meals.items():
            allergen_warning = info.get("allergen_warning", "").lower()
            if not any(a in allergen_warning for a in user_allergens_lower):
                filtered_meals[meal_type] = info
        similar_meals.append(filtered_meals)

    # Prompt Hazırlığı
    context = ""
    for i, meal in enumerate(similar_meals, 1):
        context += f"\n--- Benzer kişi {i} öğünleri ---\n"
        for meal_type, info in meal.items():
            context += f"- {meal_type}: {info['meal_name']} ({info['total_calories']} kcal)\n"

    prompt = f"""
    Sen uzman bir diyetisyen AI’sın.
    Aşağıda benzer kişilerin günlük diyet planları verilmiştir (Referans olarak kullan):

    {context}

    Bu örnekleri ve kullanıcının özelliklerini dikkate alarak;
    {request.age} yaşında {request.gender}, {request.height} cm boyunda, {request.weight} kg ağırlığında,
    {request.activity_level} aktivite seviyesinde, {request.goal} hedefi olan, {request.diet_preference} beslenen ve {request.health_condition} biri için 
    TAM OLARAK {request.days} GÜNLÜK detaylı bir beslenme planı oluştur.

    Kurallar:
    1. Her gün için 'breakfast', 'lunch', 'dinner', 'snack' öğünlerini içermeli.
    2. Alerjenleri KESİNLİKLE içermemeli: {user_allergens_str}.
    3. JSON formatı dışına çıkma.

    Lütfen cevabı SADECE aşağıdaki JSON formatında ver:

    {{
      "user_info": {{
        "age": {request.age},
        "gender": "{request.gender}",
        "height": {request.height},
        "weight": {request.weight},
        "activity_level": "{request.activity_level}",
        "goal": "{request.goal}",
        "diet_preference": "{request.diet_preference}",
        "health_condition": "{request.health_condition}",
        "duration_days": {request.days}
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

    # Gemini Çağrısı
    try:
        llm = genai.GenerativeModel("models/gemini-2.5-flash")
        response = llm.generate_content(prompt)
        cleaned_text = response.text.replace("```json", "").replace("```", "").strip()
        return json.loads(cleaned_text) # JSON olarak döndür
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Model hatası: {str(e)}")

# Çalıştırmak için terminale: uvicorn api:app --reload
