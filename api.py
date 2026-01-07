from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from typing import List, Optional, TypedDict, Literal
import os
import json
import hashlib
import google.generativeai as genai
import asyncio
from pymongo import MongoClient
from dotenv import load_dotenv
import certifi

# LangChain / LangGraph Imports
from langgraph.graph import StateGraph, END
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_core.messages import SystemMessage, HumanMessage

# 1. Ayarlar ve Bağlantılar
load_dotenv()
app = FastAPI(title="Diet AI API", docs_url="/docs", redoc_url="/redoc")

genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
MONGO_URI = os.getenv("MONGODB_URI")

# Ana Sayfa Endpoint'i (Health Check)
@app.get("/")
def read_root():
    return {"message": "Diet AI API is active! Go to /docs for usage."}

# MongoDB Bağlantısı
try:
    client = MongoClient(MONGO_URI, tlsCAFile=certifi.where())
    db = client["diet_db"]
    collection = db["diet_collection"]
    client.admin.command('ping')
    print("✅ MongoDB Bağlantısı Başarılı!")
except Exception as e:
    print(f"❌ MongoDB Hatası: {e}")

# 2. Veri Modelleri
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

class ChatRequest(BaseModel):
    message: str

# 3. Mevcut Diet Plan Endpoint'i
@app.post("/generate-diet-plan")
async def generate_diet(request: UserRequest):
    # --- 1. CACHE (HAFIZA) KONTROLÜ ---
    # Kullanıcı verisinden benzersiz bir imza (hash) oluştur
    # Bu sayede birebir aynı özelliklerdeki kişi için tekrar üretim yapmayız.
    
    sorted_allergens = sorted(request.allergens) if request.allergens else []
    
    # Tüm özellikleri birleştirip MD5 hash üretiyoruz (Parmak izi)
    cache_key_str = f"{request.age}-{request.gender}-{request.height}-{request.weight}-{request.activity_level}-{request.goal}-{request.diet_preference}-{request.health_condition}-{sorted_allergens}-{request.days}"
    cache_id = hashlib.md5(cache_key_str.encode("utf-8")).hexdigest()
    
    # Veritabanında (Cache) var mı?
    cache_collection = db["diet_cache"]
    cached_record = cache_collection.find_one({"_id": cache_id})
    
    if cached_record:
        print(f"⚡ HIZLI CEVAP: Sonuç Cache'den getirildi! ID: {cache_id}")
        return cached_record["response_data"]
    # ----------------------------------
    # Kullanıcı bilgilerini stringe çevir (Prompt için)
    user_allergens_str = ", ".join(request.allergens) if request.allergens else "Yok"

    # Ortak verileri hazırla
    query = f"{request.age} yaşında {request.gender} {request.height} cm boyunda {request.weight} kg ağırlığında {request.activity_level} aktivite seviyesinde {request.goal} hedefi olan {request.diet_preference} ve {request.health_condition} ve {user_allergens_str} sahip biri için"

    # Embedding oluştur (Sadece bir kez yapılması yeterli)
    try:
        embed_model = "models/text-embedding-004"
        embedding_response = genai.embed_content(model=embed_model, content=query)
        query_emb = embedding_response["embedding"]
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Embedding hatası: {str(e)}")

    # MongoDB Vector Search (Referans yemekleri bul)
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
                "meals": 1
            }
        }
    ]
    
    results = list(collection.aggregate(pipeline))
    
    # Benzer yemekleri hazırla
    similar_meals_context = ""
    if results:
        similar_meals = []
        user_allergens_lower = [a.lower() for a in request.allergens] if request.allergens else []
        
        for res in results:
            meals = res.get("meals", {})
            filtered_meals = {}
            for meal_type, info in meals.items():
                # Basit alerjen kontrolü (warning içinde alerjen var mı)
                allergen_warning = info.get("allergen_warning", "").lower()
                if not any(a in allergen_warning for a in user_allergens_lower):
                    filtered_meals[meal_type] = info
            if filtered_meals:
                similar_meals.append(filtered_meals)

        for i, meal in enumerate(similar_meals, 1):
            similar_meals_context += f"\n--- Benzer kişi {i} öğünleri ---\n"
            for meal_type, info in meal.items():
                similar_meals_context += f"- {meal_type}: {info.get('meal_name', '')} ({info.get('total_calories', 0)} kcal)\n"
    
    # ---------------------------------------------------------
    # TEK SEFERDE TÜM GÜNLERİ ÜRET (ESKİ YÖNTEM)
    # ---------------------------------------------------------
    prompt = f"""
    Sen uzman bir diyetisyensin.
    Aşağıdaki profile sahip kişi için {request.days} günlük yemek planını oluştur.
    
    Profil:
    {request.age} yaş, {request.gender}, {request.height}cm, {request.weight}kg.
    Aktivite: {request.activity_level}. Hedef: {request.goal}.
    Tercih: {request.diet_preference}. Durum: {request.health_condition}.
    ALERJENLER (KESİNLİKLE KULLANMA): {user_allergens_str}

    Referans Yemekler (Fikir vermesi için):
    {similar_meals_context}

    Kurallar:
    1. {request.days} günün her biri için kahvaltı, öğle, akşam, ara öğün ver.
    2. Günler arasında yemek çeşitliliği sağla (hep aynı yemekleri yazma).
    3. ÇOK KISA ve ÖZ ol. Gereksiz açıklama yapma.
    4. SADECE JSON formatında ver.

    İstenen JSON Formatı (Liste içinde objeler):
    [
        {{
          "day": 1,
          "meals": [
            {{
              "meal_type": "breakfast",
              "meal_name": "Yemek Adı",
              "ingredients": ["malzeme1"], 
              "total_calories": 500,
              "total_protein_g": 30,
              "health_benefit_note": "Kısa not"
            }},
            ...
          ],
          "day_summary": {{ "total_calories": 2000, "total_protein_g": 100 }}
        }},
        ...
    ]
    """

    daily_plans = []
    try:
        model = genai.GenerativeModel("models/gemini-2.5-flash")
        response = await model.generate_content_async(prompt)
        text = response.text.replace("```json", "").replace("```", "").strip()
        daily_plans = json.loads(text)
    except Exception as e:
        print(f"Plan üretim hatası: {e}")
        daily_plans = []

    # Sonucu birleştir
    final_response = {
        "user_info": {
            "age": request.age,
            "gender": request.gender,
            "height": request.height,
            "weight": request.weight,
            "activity_level": request.activity_level,
            "goal": request.goal,
            "diet_preference": request.diet_preference,
            "health_condition": request.health_condition,
            "duration_days": request.days
        },
        "daily_plans": daily_plans,
        "general_recommendations": [
            "Bol su için.",
            "Düzenli uyuyun.",
            "İşlenmiş gıdalardan kaçının."
        ],
        "nutritionist_note": "Bu liste yapay zeka tarafından oluşturulmuştur, lütfen doktorunuza danışın."
    }

    # --- SONUCU CACHE'E KAYDET ---
    try:
        cache_collection.insert_one({
            "_id": cache_id, 
            "response_data": final_response
        })
    except Exception as e:
        print(f"Cache yazma hatası (önemsiz): {e}")

    return final_response

# ---------------------------------------------------------------------------
# 4. LangGraph Chatbot Yapısı
# ---------------------------------------------------------------------------

# LLM Model (LangChain uyumlu)
llm_chat = ChatGoogleGenerativeAI(model="gemini-2.5-flash", google_api_key=os.getenv("GEMINI_API_KEY"))

# State (Durum) Tanımı
class AgentState(TypedDict):
    question: str
    answer: str
    category: Literal["nutrition", "chitchat", "off_topic"]

# --- Node 1: Router (Karar Verici) ---
def router_node(state: AgentState):
    question = state["question"]
    print(f"📡 Router Analiz Ediyor: {question}")
    
    system_prompt = """
    Sen bir sınıflandırma asistanısın. Gelen soruyu analiz et ve şu 3 kategoriden birini seç:
    1. 'nutrition': Beslenme, diyet, yemek kalorisi, tarifler, sağlık, kilo verme/alma ile ilgili sorular.
    2. 'chitchat': Merhaba, nasılsın, günaydın gibi basit sohbetler.
    3. 'off_topic': Araba, siyaset, tarih, kodlama veya beslenme dışı herhangi bir konu.
    
    SADECE kategoriyi yaz (nutrition, chitchat veya off_topic). Başka bir şey yazma.
    """
    
    result = llm_chat.invoke([SystemMessage(content=system_prompt), HumanMessage(content=question)])
    category = result.content.strip().lower()
    
    # Güvenlik: Eğer model saçma bir şey dönerse off_topic say
    if category not in ["nutrition", "chitchat", "off_topic"]:
        category = "off_topic"
        
    print(f"🏷️ Kategori: {category}")
    return {"category": category}

# --- Node 2: Diet Expert (RAG + Nutrition Answer) ---
def diet_rag_node(state: AgentState):
    question = state["question"]
    print("🥦 Diet Expert Çalışıyor...")
    
    # 1. RAG için Embedding
    try:
        embed_model = "models/text-embedding-004"
        embedding_response = genai.embed_content(model=embed_model, content=question)
        query_emb = embedding_response["embedding"]
        
        # 2. Vector Search (En alakalı 2 veriyi getir yeterli)
        pipeline = [
            {"$vectorSearch": {"index": "default", "path": "embedding", "queryVector": query_emb, "numCandidates": 50, "limit": 2}},
            {"$project": {"_id": 0, "meals": 1}}
        ]
        results = list(collection.aggregate(pipeline))
        
        context = ""
        if results:
            for i, res in enumerate(results, 1):
                meals = res.get("meals", {})
                context += f"\n--- Referans Bilgi {i} ---\n{str(meals)}\n"
        else:
            context = "Veritabanında spesifik benzer yemek bulunamadı, genel bilgi kullan."
            
    except Exception as e:
        print(f"RAG Hatası: {e}")
        context = "Veritabanı bağlantısında sorun oldu, genel bilgi kullan."

    # 3. Cevap Üretme
    prompt = f"""
    Sen uzman bir diyetisyensin. Kullanıcının sorusunu cevapla.
    
    Soru: {question}
    
    Referans Bilgi (Sadece senin kullanman için, kullanıcıya bunlardan bahsetme):
    {context}
    
    TALİMATLAR:
    1. Cevabın kısa, net ve bilimsel olsun.
    2. "Veritabanında bulamadım", "Referans bilgiye göre" gibi ifadeler KULLANMA. Doğrudan cevabı ver.
    3. Eğer referans bilgi yetersizse, genel diyetisyen bilgini kullan.
    """
    
    result = llm_chat.invoke(prompt)
    return {"answer": result.content}

# --- Node 3: General Chat / Off Topic ---
def general_chat_node(state: AgentState):
    category = state["category"]
    question = state["question"]
    
    if category == "chitchat":
        prompt = "Kullanıcı selam verdi veya hal hatır sordu. Kibarca cevap ver ve konuyu nazikçe diyete veya beslenmeye getir. Çok kısa tut."
    else: # off_topic
        prompt = "Kullanıcı diyet dışı bir soru sordu. Kibarca reddet ve sadece diyet, beslenme ve sağlık konularında yardımcı olabileceğini söyle."
        
    result = llm_chat.invoke([SystemMessage(content=prompt), HumanMessage(content=question)])
    return {"answer": result.content}

# --- Graph İnşası ---
workflow = StateGraph(AgentState)

workflow.add_node("router", router_node)
workflow.add_node("diet_expert", diet_rag_node)
workflow.add_node("general_handler", general_chat_node)

workflow.set_entry_point("router")

def route_decision(state: AgentState):
    if state["category"] == "nutrition":
        return "diet_expert"
    return "general_handler"

workflow.add_conditional_edges(
    "router",
    route_decision,
    {
        "diet_expert": "diet_expert",
        "general_handler": "general_handler"
    }
)

workflow.add_edge("diet_expert", END)
workflow.add_edge("general_handler", END)

# Compile Graph
app_graph = workflow.compile()

# 5. Yeni Chat Endpoint
@app.post("/chat")
async def chat_endpoint(request: ChatRequest):
    try:
        # LangGraph'ı çalıştır
        initial_state = AgentState(question=request.message, answer="", category="off_topic")
        result = app_graph.invoke(initial_state)
        return {"response": result["answer"], "category_detected": result["category"]}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Chatbot hatası: {str(e)}")

# Çalıştırmak için: uvicorn api:app --reload
