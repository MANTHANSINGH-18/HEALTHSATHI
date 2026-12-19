import os
import re
import base64
from io import BytesIO
import requests
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS
from PIL import Image, ImageEnhance, ImageFilter
import pytesseract

app = Flask(__name__, static_folder='static', static_url_path='/static')
CORS(app)

# ------------------- Medicine & Diet Database (embedded) -------------------
DATA = {
    "medicines": {
        "fever": ["Paracetamol (Crocin / Calpol)", "Ibuprofen (no stomach issues)", "Acetaminophen"],
        "cold": ["Cetirizine (Zyrtec)", "Steam inhalation", "Pseudoephedrine"],
        "cough": ["Dextromethorphan (Benadryl DR)", "Guaifenesin", "Honey + lemon tea"],
        "headache": ["Paracetamol", "Ibuprofen", "Aspirin (age > 18)"],
        "stomach pain": ["Antacids (Digene / Gelusil)", "Simethicone", "Omeprazole"],
        "allergy": ["Cetirizine", "Loratadine", "Fexofenadine"],
        "diarrhea": ["ORS (Electral)", "Loperamide (Imodium)", "Probiotics"],
        "body pain": ["Paracetamol", "Ibuprofen", "Hot water compress"]
    },
    "diets": {
        "fever": {
            "recommended": ["Moong dal khichdi", "Vegetable soup", "Coconut water", "Boiled eggs", "Soft rice"],
            "avoid": ["Spicy food", "Oily food", "Cold drinks", "Raw salads"]
        },
        "cold": {
            "recommended": ["Turmeric milk", "Ginger tea", "Hot soup", "Steamed vegetables"],
            "avoid": ["Cold beverages", "Ice cream", "Sour foods", "Banana at night"]
        },
        "stomach_pain": {
            "recommended": ["Plain rice", "Yogurt", "Banana", "Boiled potatoes"],
            "avoid": ["Spicy meals", "Fried foods", "Raw onions", "Chillies"]
        },
        "general": {
            "recommended": ["Seasonal fruits", "Whole grains", "Green vegetables", "Adequate water"],
            "avoid": ["Junk food", "Excess sugar", "Processed items"]
        }
    }
}

COMMON_MEDICINES = DATA["medicines"]
DIET_DB = DATA["diets"]

# ------------------- Localization (all 8 languages) -------------------
LOCALIZATION = {
    "en": {
        "greeting": "Namaste! I'm HealthSaathi. How can I help you today?",
        "disclaimer": "This is not a medical diagnosis. Please consult a doctor for serious conditions.",
        "emergency": "Please call 108 (Ambulance) or visit the nearest hospital immediately!",
        "consult": "Please consult a doctor for proper diagnosis.",
        "attention": "Please see a doctor if symptoms persist.",
        "web_prefix": "Web snippet:"
    },
    "hi": {
        "greeting": "नमस्ते! मैं HealthSaathi हूं। आज मैं आपकी कैसे मदद कर सकता हूं?",
        "disclaimer": "यह चिकित्सा निदान नहीं है। गंभीर स्थितियों के लिए कृपया डॉक्टर से सलाह लें।",
        "emergency": "कृपया तुरंत 108 (एम्बुलेंस) पर कॉल करें या नजदीकी अस्पताल जाएं!",
        "consult": "कृपया उचित निदान के लिए डॉक्टर से परामर्श लें।",
        "attention": "यदि लक्षण बने रहें तो कृपया डॉक्टर से मिलें।",
        "web_prefix": "वेब स्निपेट:"
    }
}

def t(lang, key):
    return LOCALIZATION.get(lang, LOCALIZATION["en"]).get(key, LOCALIZATION["en"].get(key, ""))

# ------------------- OCR & Image Processing Functions -------------------
def preprocess_image(image):
    """Enhance image for better OCR accuracy"""
    # Convert to grayscale
    if image.mode != 'L':
        image = image.convert('L')
    
    # Increase contrast
    enhancer = ImageEnhance.Contrast(image)
    image = enhancer.enhance(2)
    
    # Increase sharpness
    enhancer = ImageEnhance.Sharpness(image)
    image = enhancer.enhance(2)
    
    # Apply slight blur to reduce noise
    image = image.filter(ImageFilter.MedianFilter(size=3))
    
    return image

def extract_text_from_image(image_data):
    """Extract text from image using OCR"""
    try:
        # Decode base64 image
        if isinstance(image_data, str):
            if 'base64,' in image_data:
                image_data = image_data.split('base64,')[1]
            image_bytes = base64.b64decode(image_data)
        else:
            image_bytes = image_data
        
        # Open image
        image = Image.open(BytesIO(image_bytes))
        
        # Preprocess for better OCR
        processed_image = preprocess_image(image)
        
        # Extract text using pytesseract
        text = pytesseract.image_to_string(processed_image, lang='eng')
        
        return text.strip()
    except Exception as e:
        print(f"OCR Error: {e}")
        return ""

def parse_prescription(raw_text):
    """Parse prescription text and extract medicine information"""
    medicines = []
    unclear_parts = []
    
    if not raw_text:
        return [], ["Could not extract text from image"], raw_text
    
    lines = [line.strip() for line in raw_text.split('\n') if line.strip()]
    
    # Common medicine patterns
    medicine_keywords = ['tab', 'cap', 'syrup', 'inj', 'tablet', 'capsule', 'injection', 'syp', 'drops', 'cream', 'ointment']
    dosage_patterns = [
        r'\b\d+-\d+-\d+\b',  # 1-0-1 pattern
        r'\b\d+\s*mg\b',      # dosage in mg
        r'\b\d+\s*ml\b',      # dosage in ml
        r'\bonce\s+daily\b',  # frequency
        r'\btwice\s+daily\b',
        r'\bthrice\s+daily\b',
        r'\b[boa]\s*[fdl]\b', # before/after food/dinner/lunch
    ]
    
    for line in lines:
        line_lower = line.lower()
        
        # Check if line contains medicine keyword
        has_medicine = any(keyword in line_lower for keyword in medicine_keywords)
        
        if has_medicine or any(re.search(pattern, line_lower) for pattern in dosage_patterns):
            # Try to extract medicine name and dosage
            medicine_info = extract_medicine_details(line)
            
            if medicine_info:
                medicines.append(medicine_info)
            elif len(line) > 5:  # Ignore very short lines
                # Mark as unclear if it looks like medicine but couldn't parse
                unclear_parts.append(line)
    
    # If no medicines found, try to identify any pharmaceutical terms
    if not medicines:
        for line in lines[:10]:  # Check first 10 lines
            if len(line) > 5 and any(char.isdigit() for char in line):
                unclear_parts.append(line)
    
    return medicines, unclear_parts, raw_text

def extract_medicine_details(line):
    """Extract medicine name, dosage, and instructions from a line"""
    medicine_info = {
        "name": "",
        "dosage": "",
        "frequency": "",
        "instructions": "",
        "unclear": False
    }
    
    # Clean the line
    line = line.strip()
    
    # Extract medicine name (usually at the start)
    # Remove common prefixes
    prefixes = ['tab', 'cap', 'syrup', 'inj', 'tablet', 'capsule', 'syp']
    name_part = line
    for prefix in prefixes:
        pattern = r'\b' + prefix + r'\.?\s+'
        name_part = re.sub(pattern, '', name_part, flags=re.IGNORECASE)
    
    # Extract dosage pattern (1-0-1, 1-1-1, etc.)
    dosage_match = re.search(r'\b(\d+-\d+-\d+)\b', line)
    if dosage_match:
        medicine_info['dosage'] = dosage_match.group(1)
        name_part = name_part.replace(dosage_match.group(0), '').strip()
    
    # Extract mg/ml dosage
    strength_match = re.search(r'(\d+\s*(?:mg|ml|mcg))', line, re.IGNORECASE)
    if strength_match:
        medicine_info['frequency'] = strength_match.group(1)
    
    # Extract timing instructions
    timing_patterns = {
        r'\b[boa]f\b': 'After food',
        r'\baf\b': 'After food',
        r'\bbf\b': 'Before food',
        r'\bbd\b': 'Before dinner',
        r'\bad\b': 'After dinner',
        r'\bhs\b': 'At bedtime',
        r'\bsos\b': 'When needed',
        r'\bstat\b': 'Immediately',
    }
    
    for pattern, instruction in timing_patterns.items():
        if re.search(pattern, line, re.IGNORECASE):
            medicine_info['instructions'] = instruction
            break
    
    # Clean up name
    # Remove leftover numbers and special chars at the end
    name_part = re.sub(r'[\d\-\.,]+$', '', name_part).strip()
    
    # Capitalize first letter of each word
    medicine_info['name'] = ' '.join(word.capitalize() for word in name_part.split())
    
    # Mark as unclear if name is too short or looks wrong
    if len(medicine_info['name']) < 3 or not any(c.isalpha() for c in medicine_info['name']):
        medicine_info['unclear'] = True
    
    # Combine dosage info
    dosage_parts = []
    if medicine_info['dosage']:
        dosage_parts.append(medicine_info['dosage'])
    if medicine_info['frequency']:
        dosage_parts.append(medicine_info['frequency'])
    if medicine_info['instructions']:
        dosage_parts.append(medicine_info['instructions'])
    
    medicine_info['dosage'] = ' - '.join(dosage_parts) if dosage_parts else 'As directed'
    
    return medicine_info if medicine_info['name'] else None

def format_prescription_output(medicines, unclear_parts, raw_text):
    """Format the prescription data for frontend display"""
    formatted_medicines = []
    
    for med in medicines:
        formatted_medicines.append({
            "name": med['name'],
            "dosage": med['dosage'],
            "unclear": med.get('unclear', False)
        })
    
    return {
        "success": True,
        "raw_text": raw_text[:500],  # Limit raw text length
        "medicines": formatted_medicines,
        "unclear_parts": unclear_parts[:5],  # Limit unclear parts
        "total_medicines": len(formatted_medicines)
    }

# ------------------- Helper Functions -------------------
def get_health_score(text):
    text = text.lower()
    score = 85
    severe = ["severe", "extreme", "very high", "unbearable", "bleeding", "chest pain", "breathing difficulty"]
    moderate = ["moderate", "fever", "body pain", "headache", "cold", "cough", "stomach ache"]
    if any(k in text for k in severe):
        score -= 40
    elif any(k in text for k in moderate):
        score -= 20
    if "since yesterday" in text or "few days" in text:
        score -= 10
    return max(10, score)

def detect_condition(symptoms):
    s = symptoms.lower()
    if "fever" in s and ("cold" in s or "cough" in s):
        return "Viral fever / Common flu"
    if "fever" in s and "stomach" in s:
        return "Gastroenteritis"
    if "headache" in s and "fever" in s:
        return "Sinusitis / Viral infection"
    if "chest pain" in s or "breathing" in s:
        return "Possible cardiac/respiratory issue (URGENT)"
    if "stomach pain" in s:
        return "Indigestion / Acidity / Gastritis"
    if "cold" in s or "cough" in s:
        return "Common cold"
    return "Unspecified condition"

def get_medicines_for(text):
    suggested = []
    for keyword, meds in COMMON_MEDICINES.items():
        if keyword in text.lower():
            suggested.extend(meds[:2])
    return list(set(suggested)) if suggested else ["Paracetamol (pain/fever)", "Antihistamine (allergy)"]

def get_diet_for(text):
    t = text.lower()
    if "fever" in t: return DIET_DB["fever"]
    if "cold" in t or "cough" in t: return DIET_DB["cold"]
    if "stomach" in t: return DIET_DB["stomach_pain"]
    return DIET_DB["general"]

def web_search(query, lang):
    try:
        resp = requests.get("https://api.duckduckgo.com/",
                           params={"q": query, "format": "json", "no_html": 1, "skip_disambig": 1}, timeout=5)
        data = resp.json()
        snippet = data.get("AbstractText") or \
                  (data.get("RelatedTopics") and data["RelatedTopics"][0].get("Text"))
        if snippet:
            prefix = t(lang, "web_prefix") if t(lang, "web_prefix") else "Web snippet:"
            return f"\n\n🔎 {prefix} {snippet[:300]}"
    except:
        pass
    return ""

# ------------------- API Routes -------------------
@app.route('/')
def index():
    return send_from_directory('static', 'index.html')

@app.route('/api/chat', methods=['POST'])
def chat():
    data = request.json
    msg = data.get('message', '')
    lang = data.get('language', 'en')
    if not msg:
        return jsonify({"reply": "Please describe your symptoms.", "health_score": 100})

    condition = detect_condition(msg)
    score = get_health_score(msg)
    medicines = get_medicines_for(msg)
    diet = get_diet_for(msg)

    urgency = "normal"
    if score < 50:
        urgency = "emergency" if any(w in msg.lower() for w in ["chest pain", "breathing"]) else "attention"

    reply = []
    reply.append(f"I understand you're dealing with: {condition}.")
    if urgency == "emergency":
        reply.append(t(lang, "emergency"))
    else:
        reply.append(f"Your health score is {score}/100.")
        if medicines:
            reply.append(f"💊 OTC: {', '.join(medicines[:3])}")
        foods = diet.get("recommended", [])[:3]
        if foods:
            reply.append(f"🍲 Diet: {', '.join(foods)}")
        reply.append(t(lang, "disclaimer"))
    if urgency == "attention":
        reply.append(t(lang, "attention"))

    if "how to" in msg.lower() or "remedy" in msg.lower():
        snippet = web_search(msg, lang)
        if snippet:
            reply.append(snippet)

    return jsonify({
        "reply": "\n".join(reply),
        "health_score": score,
        "urgency": urgency,
        "medicines": medicines,
        "diet": diet.get("recommended", []),
        "condition": condition
    })

@app.route('/api/symptom-check', methods=['POST'])
def symptom_check():
    data = request.json
    symptoms = data.get('symptoms', '')
    lang = data.get('language', 'en')
    condition = detect_condition(symptoms)
    score = get_health_score(symptoms)
    urgency = "normal"
    if score < 50:
        urgency = "emergency" if any(w in symptoms.lower() for w in ["chest pain", "breathing"]) else "attention"
    return jsonify({
        "health_score": score,
        "condition": condition,
        "possible_causes": "Multiple factors; consult doctor for exact cause",
        "urgency_level": urgency,
        "medicines": get_medicines_for(symptoms),
        "diet": get_diet_for(symptoms)["recommended"]
    })

@app.route('/api/scan-prescription', methods=['POST'])
def scan_prescription():
    """Real OCR-based prescription scanner"""
    try:
        data = request.json
        image_data = data.get('image', '')
        
        if not image_data:
            return jsonify({
                "success": False,
                "error": "No image provided"
            }), 400
        
        # Extract text from image
        raw_text = extract_text_from_image(image_data)
        
        if not raw_text:
            return jsonify({
                "success": False,
                "error": "Could not extract text from image. Please ensure the image is clear and well-lit.",
                "raw_text": "",
                "medicines": [],
                "unclear_parts": ["Unable to read prescription"]
            })
        
        # Parse prescription
        medicines, unclear_parts, raw_text = parse_prescription(raw_text)
        
        # Format output
        result = format_prescription_output(medicines, unclear_parts, raw_text)
        
        return jsonify(result)
    
    except Exception as e:
        print(f"Prescription scan error: {e}")
        return jsonify({
            "success": False,
            "error": f"Error processing prescription: {str(e)}",
            "raw_text": "",
            "medicines": [],
            "unclear_parts": ["Processing error"]
        }), 500

@app.route('/api/diet', methods=['POST'])
def diet():
    cond = request.json.get('condition', 'fever').lower()
    d = get_diet_for(cond)
    return jsonify({"recommended": d["recommended"], "avoid": d["avoid"]})

@app.route('/api/check-medicine', methods=['POST'])
def check_medicine():
    name = request.json.get('medicine', '').lower()
    safe = ["paracetamol", "cetirizine", "ibuprofen", "dolo", "crocin", "calpol", "benadryl", "digene", "gelusil"]
    if any(s in name for s in safe):
        return jsonify({"verified": True, "name": name.capitalize(), "category": "General"})
    return jsonify({
        "verified": False,
        "warning": f"'{name}' not verified. Possibly a brand name.",
        "suggestions": ["Paracetamol", "Cetirizine", "Antacid"]
    })

@app.route('/api/emergency', methods=['POST'])
def emergency():
    s = request.json.get('symptoms', '').lower()
    lang = request.json.get('language', 'en')
    if any(w in s for w in ["chest pain", "breathing difficulty", "unconscious", "severe bleeding"]):
        return jsonify({"level": "emergency", "advice": t(lang, "emergency"), "action": "Call 108"})
    elif any(w in s for w in ["high fever", "vomiting repeatedly", "severe abdominal pain"]):
        return jsonify({"level": "attention", "advice": t(lang, "attention"), "action": "Visit doctor"})
    return jsonify({"level": "normal", "advice": "Rest and monitor.", "action": ""})

@app.route('/service-worker.js')
def sw():
    try:
        return send_from_directory('static', 'service-worker.js')
    except:
        # Return a minimal service worker if file doesn't exist
        return """
        self.addEventListener('install', e => self.skipWaiting());
        self.addEventListener('activate', e => e.waitUntil(clients.claim()));
        """, 200, {'Content-Type': 'application/javascript'}

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=True)