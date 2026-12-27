"""Every sentence the agent can say to a customer, in four languages.

Nothing customer-facing is written by an LLM: the state machine picks a key,
and render() fills the placeholders. That is how we can be sure the agent never
promises anything the brand did not agree to (see safety/guard.py).

Languages:
    en        English
    hinglish  Hindi typed in Roman letters, the way people type it on WhatsApp
    hi        Hindi in Devanagari, with the respectful "आप" forms
    ta        Tamil in Tamil script, with the respectful "-ங்கள்" forms

Style rules for anyone editing this file:
    - short and polite, one clear question per message
    - no emojis and no markdown
    - a confirmation always ends by telling the customer what to reply
    - never use a word that safety/guard.py blocks (tests check every template)
"""
from datetime import date

LANGUAGES = ("en", "hinglish", "hi", "ta")

# Added to the first message and to the reminder, so the customer always knows
# how to stop the messages (a legal requirement from the client).
_STOP_HINT = {
    "en": " Reply STOP if you do not want these messages.",
    "hinglish": " Agar aap ye messages nahi chahte to STOP likh kar bhejiye.",
    "hi": " अगर आप ये संदेश नहीं चाहते तो STOP लिखकर भेजें।",
    "ta": " இந்த மெசேஜ்கள் வேண்டாம் என்றால் STOP என்று அனுப்புங்கள்.",
}

# The start of every opening message: who we are and which order this is about.
_HELLO = {
    "en": "Hello {name}, this is Dellivery about your {brand} order. ",
    "hinglish": "Namaste {name}, Dellivery se message hai, aapke {brand} order ke baare mein. ",
    "hi": "नमस्ते {name}, यह Dellivery की ओर से आपके {brand} ऑर्डर के बारे में संदेश है। ",
    "ta": "வணக்கம் {name}, உங்கள் {brand} ஆர்டர் பற்றி Dellivery-யிலிருந்து தொடர்பு கொள்கிறோம். ",
}

# The end of every confirmation. Customers in the sample conversations answer
# "Haan sahi hai", "हाँ, सही है", "ஆம், சரி", so we ask for the word they would
# naturally use in their own language.
_YES_NO_HI = 'सही है तो "हाँ" लिखें, '
_YES_NO_TA = 'சரி என்றால் "ஆம்" என்று அனுப்புங்கள், '


TEMPLATES = {
    # ------------------------------------------------------------------
    # The invite: carries the chat link to the customer. The desk sends it
    # from the console on WhatsApp or SMS. No customer name in it, because it
    # travels outside our own chat.
    # ------------------------------------------------------------------
    "chat_invite": {
        "en": "Hello, this is Dellivery. We could not deliver your {brand} order. "
        "Please open this link to tell us what to do next: {link}",
        "hinglish": "Namaste, Dellivery se message hai. Aapka {brand} order deliver nahi ho paya. "
        "Aage kya karna hai, ye batane ke liye is link ko kholiye: {link}",
        "hi": "नमस्ते, यह Dellivery की ओर से संदेश है। आपका {brand} ऑर्डर डिलीवर नहीं हो पाया। "
        "आगे क्या करना है, यह बताने के लिए कृपया यह लिंक खोलें: {link}",
        "ta": "வணக்கம், Dellivery-யிலிருந்து தொடர்பு கொள்கிறோம். உங்கள் {brand} ஆர்டரை டெலிவரி செய்ய முடியவில்லை. "
        "அடுத்து என்ன செய்யலாம் என்று சொல்ல இந்த இணைப்பைத் திறங்கள்: {link}",
    },
    # ------------------------------------------------------------------
    # Opening messages, one per NDR reason code
    # ------------------------------------------------------------------
    "opening_CUSTOMER_NOT_REACHABLE": {
        "en": _HELLO["en"]
        + "Our courier came to deliver it but could not reach you. "
        "Which day should we come again, and in the morning, afternoon or evening?"
        + _STOP_HINT["en"],
        "hinglish": _HELLO["hinglish"]
        + "Hamara courier delivery ke liye aaya tha par aapse baat nahi ho payi. "
        "Dobara kis din aayein, aur subah, dopahar ya shaam mein?"
        + _STOP_HINT["hinglish"],
        "hi": _HELLO["hi"]
        + "हमारा कूरियर डिलीवरी के लिए आया था, पर आपसे संपर्क नहीं हो पाया। "
        "हम दोबारा किस दिन आएँ, और सुबह, दोपहर या शाम में?"
        + _STOP_HINT["hi"],
        "ta": _HELLO["ta"]
        + "எங்கள் கூரியர் டெலிவரி செய்ய வந்தபோது உங்களைத் தொடர்பு கொள்ள முடியவில்லை. "
        "மீண்டும் எந்த நாளில் வரலாம், காலை, மதியம், மாலை இதில் எந்த நேரம் வசதி?"
        + _STOP_HINT["ta"],
    },
    "opening_ADDRESS_ISSUE": {
        "en": _HELLO["en"]
        + "Our courier could not find your address. "
        "Please send your house number and street, a nearby landmark and your 6-digit pincode."
        + _STOP_HINT["en"],
        "hinglish": _HELLO["hinglish"]
        + "Courier ko aapka address nahi mila. "
        "Please apna ghar number aur gali, paas ka koi landmark aur 6 digit ka pincode bhej dijiye."
        + _STOP_HINT["hinglish"],
        "hi": _HELLO["hi"]
        + "कूरियर को आपका पता नहीं मिला। "
        "कृपया अपना मकान नंबर और गली, पास का कोई लैंडमार्क और 6 अंकों का पिनकोड भेज दीजिए।"
        + _STOP_HINT["hi"],
        "ta": _HELLO["ta"]
        + "எங்கள் கூரியரால் உங்கள் முகவரியைக் கண்டுபிடிக்க முடியவில்லை. "
        "தயவுசெய்து வீட்டு எண் மற்றும் தெரு, அருகிலுள்ள லேண்ட்மார்க், 6 இலக்க பின்கோடு ஆகியவற்றை அனுப்புங்கள்."
        + _STOP_HINT["ta"],
    },
    "opening_FUTURE_DELIVERY_REQUESTED": {
        "en": _HELLO["en"]
        + "You asked for it to be delivered on a later day. "
        "Which day suits you, and do you prefer morning, afternoon or evening?"
        + _STOP_HINT["en"],
        "hinglish": _HELLO["hinglish"]
        + "Aapne delivery baad mein karne ko kaha tha. "
        "Kis din delivery chahiye, aur subah, dopahar ya shaam mein?"
        + _STOP_HINT["hinglish"],
        "hi": _HELLO["hi"]
        + "आपने डिलीवरी बाद में करने को कहा था। "
        "आपको किस दिन डिलीवरी चाहिए, और सुबह, दोपहर या शाम में?"
        + _STOP_HINT["hi"],
        "ta": _HELLO["ta"]
        + "டெலிவரியை வேறு நாளில் செய்யச் சொல்லியிருந்தீர்கள். "
        "எந்த நாளில் டெலிவரி வேண்டும், காலை, மதியம், மாலை இதில் எந்த நேரம் வசதி?"
        + _STOP_HINT["ta"],
    },
    # Deliberately neutral: we do not say "you refused". Sometimes a family
    # member turned the courier away, and the client told us not to argue.
    "opening_CUSTOMER_REFUSED": {
        "en": _HELLO["en"]
        + "It could not be delivered on our last visit. "
        "Would you like us to deliver it again, or should we return it to the seller?"
        + _STOP_HINT["en"],
        "hinglish": _HELLO["hinglish"]
        + "Pichhli baar order deliver nahi ho paya. "
        "Kya hum dobara delivery karein, ya ise seller ko wapas bhej dein?"
        + _STOP_HINT["hinglish"],
        "hi": _HELLO["hi"]
        + "पिछली बार ऑर्डर डिलीवर नहीं हो पाया। "
        "क्या हम दोबारा डिलीवरी करें, या इसे विक्रेता को वापस भेज दें?"
        + _STOP_HINT["hi"],
        "ta": _HELLO["ta"]
        + "கடந்த முறை ஆர்டரை டெலிவரி செய்ய முடியவில்லை. "
        "மீண்டும் டெலிவரி செய்யலாமா, அல்லது விற்பனையாளருக்குத் திருப்பி அனுப்பலாமா?"
        + _STOP_HINT["ta"],
    },
    "opening_COD_NOT_READY": {
        "en": _HELLO["en"]
        + "The cash payment of ₹{amount} was not ready when our courier came. "
        "Should we bring it again on another day, or would you like to pay online?"
        + _STOP_HINT["en"],
        "hinglish": _HELLO["hinglish"]
        + "Jab courier aaya tha tab ₹{amount} cash ready nahi tha. "
        "Kya hum kisi aur din dobara layein, ya aap online pay karna chahenge?"
        + _STOP_HINT["hinglish"],
        "hi": _HELLO["hi"]
        + "जब कूरियर आया था तब ₹{amount} नकद तैयार नहीं था। "
        "क्या हम किसी और दिन दोबारा लाएँ, या आप ऑनलाइन भुगतान करना चाहेंगे?"
        + _STOP_HINT["hi"],
        "ta": _HELLO["ta"]
        + "கூரியர் வந்தபோது ₹{amount} பணம் தயாராக இல்லை. "
        "வேறு நாளில் மீண்டும் கொண்டு வரலாமா, அல்லது ஆன்லைனில் செலுத்த விரும்புகிறீர்களா?"
        + _STOP_HINT["ta"],
    },

    # ------------------------------------------------------------------
    # Collecting a re-attempt day and slot
    # ------------------------------------------------------------------
    "ask_day_and_slot": {
        "en": "Which day should we deliver? We can come today or in the next 3 days, "
        "except Sunday. Please also tell us morning, afternoon or evening.",
        "hinglish": "Kis din delivery karein? Hum aaj ya agle 3 din mein aa sakte hain, "
        "Sunday ko nahi. Saath mein bataiye: subah, dopahar ya shaam?",
        "hi": "किस दिन डिलीवरी करें? हम आज या अगले 3 दिनों में आ सकते हैं, "
        "रविवार को नहीं। साथ में बताइए: सुबह, दोपहर या शाम?",
        "ta": "எந்த நாளில் டெலிவரி செய்யலாம்? இன்று அல்லது அடுத்த 3 நாட்களில் வரலாம், "
        "ஞாயிறு தவிர. காலை, மதியம், மாலை இதில் எந்த நேரம் என்பதையும் சொல்லுங்கள்.",
    },
    "ask_day": {
        "en": "Noted, {slot}. Which day should we deliver? "
        "We can come today or in the next 3 days, except Sunday.",
        "hinglish": "Theek hai, {slot}. Kis din delivery karein? "
        "Hum aaj ya agle 3 din mein aa sakte hain, Sunday ko nahi.",
        "hi": "ठीक है, {slot}। किस दिन डिलीवरी करें? "
        "हम आज या अगले 3 दिनों में आ सकते हैं, रविवार को नहीं।",
        "ta": "சரி, {slot}. எந்த நாளில் டெலிவரி செய்யலாம்? "
        "இன்று அல்லது அடுத்த 3 நாட்களில் வரலாம், ஞாயிறு தவிர.",
    },
    "ask_slot": {
        "en": "Noted, {day}. Would you like the delivery in the morning, afternoon or evening?",
        "hinglish": "Theek hai, {day}. Delivery subah, dopahar ya shaam mein chahiye?",
        "hi": "ठीक है, {day}। डिलीवरी सुबह, दोपहर या शाम में चाहिए?",
        "ta": "சரி, {day}. டெலிவரி காலை, மதியம், மாலை இதில் எப்போது வேண்டும்?",
    },
    "offer_next_valid_day": {
        "en": "Sorry, we cannot deliver on that day. We deliver within the next 3 days "
        "and not on Sundays. The nearest day we can come is {day}, {slot}. "
        "Reply YES to confirm or NO to pick another day.",
        "hinglish": "Sorry, us din delivery nahi ho sakti. Hum agle 3 din ke andar delivery "
        "karte hain, Sunday ko nahi. Sabse paas ka din hai {day}, {slot}. "
        "Confirm karne ke liye YES likhiye, doosra din chunne ke liye NO.",
        "hi": "माफ़ कीजिए, उस दिन डिलीवरी नहीं हो सकती। हम अगले 3 दिनों के अंदर डिलीवरी "
        "करते हैं, रविवार को नहीं। सबसे नज़दीकी दिन है {day}, {slot}। "
        'ठीक है तो "हाँ" लिखें, दूसरा दिन चुनना है तो "नहीं" लिखें।',
        "ta": "மன்னிக்கவும், அந்த நாளில் டெலிவரி செய்ய முடியாது. அடுத்த 3 நாட்களுக்குள் "
        "மட்டுமே டெலிவரி செய்கிறோம், ஞாயிறு கிடையாது. அருகிலுள்ள நாள்: {day}, {slot}. "
        + _YES_NO_TA + 'வேறு நாள் வேண்டுமென்றால் "இல்லை" என்று அனுப்புங்கள்.',
    },
    "no_valid_day": {
        "en": "Sorry, we could not work out a delivery day from that. We can come today "
        "or in the next 3 days, except Sunday. Which day suits you?",
        "hinglish": "Sorry, delivery ka din samajh nahi aaya. Hum aaj ya agle 3 din mein "
        "aa sakte hain, Sunday ko nahi. Kaun sa din theek rahega?",
        "hi": "माफ़ कीजिए, डिलीवरी का दिन समझ नहीं आया। हम आज या अगले 3 दिनों में "
        "आ सकते हैं, रविवार को नहीं। कौन सा दिन ठीक रहेगा?",
        "ta": "மன்னிக்கவும், டெலிவரி நாள் எங்களுக்குப் புரியவில்லை. இன்று அல்லது அடுத்த "
        "3 நாட்களில் வரலாம், ஞாயிறு தவிர. எந்த நாள் வசதி?",
    },

    # ------------------------------------------------------------------
    # Collecting a corrected address
    # ------------------------------------------------------------------
    "ask_address": {
        "en": "Please send your full address: house number and street, "
        "a nearby landmark and your 6-digit pincode.",
        "hinglish": "Please apna poora address bhejiye: ghar number aur gali, "
        "paas ka landmark aur 6 digit ka pincode.",
        "hi": "कृपया अपना पूरा पता भेजिए: मकान नंबर और गली, "
        "पास का लैंडमार्क और 6 अंकों का पिनकोड।",
        "ta": "தயவுசெய்து உங்கள் முழு முகவரியை அனுப்புங்கள்: வீட்டு எண் மற்றும் தெரு, "
        "அருகிலுள்ள லேண்ட்மார்க், 6 இலக்க பின்கோடு.",
    },
    "ask_line1": {
        "en": "Thank you. Please send your house or flat number and street name.",
        "hinglish": "Dhanyavaad. Please apna ghar ya flat number aur gali ka naam bhejiye.",
        "hi": "धन्यवाद। कृपया अपना मकान या फ्लैट नंबर और गली का नाम भेजिए।",
        "ta": "நன்றி. தயவுசெய்து உங்கள் வீட்டு அல்லது பிளாட் எண் மற்றும் தெரு பெயரை அனுப்புங்கள்.",
    },
    "ask_landmark": {
        "en": "Thank you. Please tell us a landmark near your house, "
        "such as a shop, school or temple.",
        "hinglish": "Dhanyavaad. Ghar ke paas ka koi landmark bataiye, "
        "jaise dukaan, school ya mandir.",
        "hi": "धन्यवाद। घर के पास का कोई लैंडमार्क बताइए, जैसे दुकान, स्कूल या मंदिर।",
        "ta": "நன்றி. உங்கள் வீட்டுக்கு அருகிலுள்ள ஒரு லேண்ட்மார்க் சொல்லுங்கள், "
        "உதாரணமாக கடை, பள்ளி அல்லது கோயில்.",
    },
    "ask_pincode": {
        "en": "Thank you. Please send your 6-digit pincode.",
        "hinglish": "Dhanyavaad. Please apna 6 digit ka pincode bhejiye.",
        "hi": "धन्यवाद। कृपया अपना 6 अंकों का पिनकोड भेजिए।",
        "ta": "நன்றி. தயவுசெய்து உங்கள் 6 இலக்க பின்கோடை அனுப்புங்கள்.",
    },
    "pincode_invalid": {
        "en": "{pincode} does not look like a valid pincode. A pincode has 6 digits. "
        "Please send it again.",
        "hinglish": "{pincode} sahi pincode nahi lag raha. Pincode 6 digit ka hota hai. "
        "Please dobara bhejiye.",
        "hi": "{pincode} सही पिनकोड नहीं लग रहा। पिनकोड 6 अंकों का होता है। "
        "कृपया दोबारा भेजिए।",
        "ta": "{pincode} சரியான பின்கோடாகத் தெரியவில்லை. பின்கோடு 6 இலக்கங்கள் கொண்டது. "
        "தயவுசெய்து மீண்டும் அனுப்புங்கள்.",
    },
    "pincode_not_serviceable": {
        "en": "Sorry, we do not deliver to pincode {pincode}. Do you have another address "
        "with a different pincode where we can deliver?",
        "hinglish": "Sorry, pincode {pincode} par hamari delivery nahi hoti. Kya aapke paas "
        "kisi aur pincode ka address hai jahan hum delivery kar sakein?",
        "hi": "माफ़ कीजिए, पिनकोड {pincode} पर हमारी डिलीवरी नहीं होती। क्या आपके पास "
        "किसी और पिनकोड का पता है जहाँ हम डिलीवरी कर सकें?",
        "ta": "மன்னிக்கவும், {pincode} பின்கோடுக்கு நாங்கள் டெலிவரி செய்வதில்லை. "
        "டெலிவரி செய்யக்கூடிய வேறு பின்கோடில் உங்களுக்கு முகவரி உள்ளதா?",
    },

    # ------------------------------------------------------------------
    # Confirmations: read the details back, then a clear yes/no question
    # ------------------------------------------------------------------
    "confirm_reattempt": {
        "en": "To confirm: delivery {day}, {slot}. Is that right? "
        "Reply YES to confirm or NO to change it.",
        "hinglish": "Confirm kar lete hain: delivery {day}, {slot}. Kya ye sahi hai? "
        "Sahi hai to YES likhiye, badalna hai to NO.",
        "hi": "पक्का कर लेते हैं: डिलीवरी {day}, {slot}। क्या यह सही है? "
        + _YES_NO_HI + 'बदलना है तो "नहीं" लिखें।',
        "ta": "உறுதி செய்கிறோம்: டெலிவரி {day}, {slot}. இது சரியா? "
        + _YES_NO_TA + 'மாற்ற வேண்டுமென்றால் "இல்லை" என்று அனுப்புங்கள்.',
    },
    "confirm_address": {
        "en": "To confirm your address: {line1}, near {landmark}, pincode {pincode}. "
        "Is that right? Reply YES to confirm or NO to change it.",
        "hinglish": "Confirm kar lete hain, aapka address: {line1}, {landmark} ke paas, "
        "pincode {pincode}. Kya ye sahi hai? Sahi hai to YES likhiye, badalna hai to NO.",
        "hi": "पक्का कर लेते हैं, आपका पता: {line1}, {landmark} के पास, पिनकोड {pincode}। "
        "क्या यह सही है? " + _YES_NO_HI + 'बदलना है तो "नहीं" लिखें।',
        "ta": "உறுதி செய்கிறோம், உங்கள் முகவரி: {line1}, {landmark} அருகில், "
        "பின்கோடு {pincode}. இது சரியா? "
        + _YES_NO_TA + 'மாற்ற வேண்டுமென்றால் "இல்லை" என்று அனுப்புங்கள்.',
    },
    # The customer told us there is no landmark: read back what will be written.
    "confirm_address_no_landmark": {
        "en": "To confirm your address: {line1}, pincode {pincode}, with no landmark. "
        "Is that right? Reply YES to confirm or NO to change it.",
        "hinglish": "Confirm kar lete hain, aapka address: {line1}, pincode {pincode}, "
        "koi landmark nahi. Kya ye sahi hai? Sahi hai to YES likhiye, badalna hai to NO.",
        "hi": "पक्का कर लेते हैं, आपका पता: {line1}, पिनकोड {pincode}, कोई लैंडमार्क नहीं। "
        "क्या यह सही है? " + _YES_NO_HI + 'बदलना है तो "नहीं" लिखें।',
        "ta": "உறுதி செய்கிறோம், உங்கள் முகவரி: {line1}, பின்கோடு {pincode}, "
        "லேண்ட்மார்க் இல்லை. இது சரியா? "
        + _YES_NO_TA + 'மாற்ற வேண்டுமென்றால் "இல்லை" என்று அனுப்புங்கள்.',
    },
    "confirm_prepaid": {
        "en": "To confirm: you will pay ₹{amount} online instead of cash, and we will send "
        "you a payment link. Is that right? "
        "Reply YES to confirm or NO to keep cash on delivery.",
        "hinglish": "Confirm kar lete hain: aap cash ki jagah ₹{amount} online pay karenge, "
        "aur hum aapko payment link bhejenge. Kya ye sahi hai? "
        "Sahi hai to YES likhiye, cash on delivery rakhna hai to NO.",
        "hi": "पक्का कर लेते हैं: आप नकद की जगह ₹{amount} ऑनलाइन भुगतान करेंगे, "
        "और हम आपको भुगतान का लिंक भेजेंगे। क्या यह सही है? "
        + _YES_NO_HI + 'नकद ही देना है तो "नहीं" लिखें।',
        "ta": "உறுதி செய்கிறோம்: நீங்கள் ரொக்கத்திற்குப் பதிலாக ₹{amount} ஆன்லைனில் "
        "செலுத்துவீர்கள், நாங்கள் பேமெண்ட் லிங்க் அனுப்புவோம். இது சரியா? "
        + _YES_NO_TA + 'ரொக்கமாகவே செலுத்த வேண்டுமென்றால் "இல்லை" என்று அனுப்புங்கள்.',
    },
    "confirm_rto": {
        "en": "To confirm: we will cancel the delivery and return the parcel to the seller. "
        "Is that right? Reply YES to confirm or NO to keep the order.",
        "hinglish": "Confirm kar lete hain: hum delivery cancel karke parcel seller ko wapas "
        "bhej denge. Kya ye sahi hai? Sahi hai to YES likhiye, order rakhna hai to NO.",
        "hi": "पक्का कर लेते हैं: हम डिलीवरी रद्द करके पार्सल विक्रेता को वापस भेज देंगे। "
        "क्या यह सही है? " + _YES_NO_HI + 'ऑर्डर रखना है तो "नहीं" लिखें।',
        "ta": "உறுதி செய்கிறோம்: டெலிவரியை ரத்து செய்து, பார்சலை விற்பனையாளருக்குத் "
        "திருப்பி அனுப்புவோம். இது சரியா? "
        + _YES_NO_TA + 'ஆர்டர் வேண்டுமென்றால் "இல்லை" என்று அனுப்புங்கள்.',
    },

    # ------------------------------------------------------------------
    # Done: the TMS has been updated
    # ------------------------------------------------------------------
    "done_reattempt": {
        "en": "Done. Your delivery is booked for {day}, {slot}. "
        "Please keep your phone reachable. Thank you.",
        "hinglish": "Ho gaya. Aapki delivery {day}, {slot} ke liye book ho gayi hai. "
        "Please apna phone chalu rakhiye. Dhanyavaad.",
        "hi": "हो गया। आपकी डिलीवरी {day}, {slot} के लिए तय हो गई है। "
        "कृपया अपना फ़ोन चालू रखिए। धन्यवाद।",
        "ta": "முடிந்தது. உங்கள் டெலிவரி {day}, {slot} நேரத்திற்குப் பதிவு செய்யப்பட்டது. "
        "தயவுசெய்து உங்கள் போனை ஆன் செய்து வைத்திருங்கள். நன்றி.",
    },
    "done_address": {
        "en": "Done. Your address has been updated and our courier will use it "
        "for the next delivery attempt. Thank you.",
        "hinglish": "Ho gaya. Aapka address update ho gaya hai, agli delivery isi address "
        "par aayegi. Dhanyavaad.",
        "hi": "हो गया। आपका पता बदल दिया गया है, अगली डिलीवरी इसी पते पर आएगी। धन्यवाद।",
        "ta": "முடிந்தது. உங்கள் முகவரி மாற்றப்பட்டது, அடுத்த டெலிவரி இந்த முகவரிக்கே வரும். நன்றி.",
    },
    # The link is the last thing in the message, with no full stop after it,
    # so chat apps turn exactly the link into something tappable.
    "done_prepaid": {
        "en": "Done. Once the payment is made, we will deliver your order. Thank you. "
        "Please pay using this link: {link}",
        "hinglish": "Ho gaya. Payment hone ke baad hum aapka order deliver karenge. Dhanyavaad. "
        "Please is link se payment kar dijiye: {link}",
        "hi": "हो गया। भुगतान होने के बाद हम आपका ऑर्डर डिलीवर करेंगे। धन्यवाद। "
        "कृपया इस लिंक से भुगतान कर दीजिए: {link}",
        "ta": "முடிந்தது. பணம் செலுத்தியதும் உங்கள் ஆர்டரை டெலிவரி செய்வோம். நன்றி. "
        "இந்த லிங்கில் பணம் செலுத்துங்கள்: {link}",
    },
    # The TMS made the switch but gave us no link to show.
    "done_prepaid_no_link": {
        "en": "Done. Your order is changed to online payment. We cannot show the payment link here "
        "right now. Please contact us to get it: {contact}",
        "hinglish": "Ho gaya. Aapka order online payment par badal diya hai. Payment link abhi yahan "
        "nahi dikha sakte. Link ke liye humse sampark kijiye: {contact}",
        "hi": "हो गया। आपका ऑर्डर ऑनलाइन भुगतान पर बदल दिया गया है। भुगतान का लिंक हम अभी यहाँ "
        "नहीं दिखा सकते। लिंक के लिए कृपया हमसे संपर्क करें: {contact}",
        "ta": "முடிந்தது. உங்கள் ஆர்டர் ஆன்லைன் பேமெண்ட்டுக்கு மாற்றப்பட்டது. பேமெண்ட் லிங்க்கை இப்போது "
        "இங்கே காட்ட முடியவில்லை. லிங்க் பெற எங்களைத் தொடர்பு கொள்ளுங்கள்: {contact}",
    },
    "done_rto": {
        "en": "Done. The delivery is cancelled and the parcel will go back to the seller. "
        "Thank you.",
        "hinglish": "Ho gaya. Delivery cancel ho gayi hai aur parcel seller ko wapas chala "
        "jayega. Dhanyavaad.",
        "hi": "हो गया। डिलीवरी रद्द कर दी गई है और पार्सल विक्रेता को वापस चला जाएगा। धन्यवाद।",
        "ta": "முடிந்தது. டெலிவரி ரத்து செய்யப்பட்டது, பார்சல் விற்பனையாளருக்குத் "
        "திருப்பி அனுப்பப்படும். நன்றி.",
    },

    # ------------------------------------------------------------------
    # Everything else
    # ------------------------------------------------------------------
    "denied": {
        "en": "No problem, nothing has been changed. What would you like instead: "
        "a new delivery day, a corrected address, paying online, or returning the parcel?",
        "hinglish": "Koi baat nahi, kuch bhi badla nahi gaya hai. Aap kya chahenge: "
        "delivery ka naya din, address theek karna, online payment, ya parcel wapas bhejna?",
        "hi": "कोई बात नहीं, कुछ भी बदला नहीं गया है। आप क्या चाहेंगे: "
        "डिलीवरी का नया दिन, पता ठीक करना, ऑनलाइन भुगतान, या पार्सल वापस भेजना?",
        "ta": "பரவாயில்லை, எதுவும் மாற்றப்படவில்லை. உங்களுக்கு எது வேண்டும்: "
        "புதிய டெலிவரி நாள், முகவரி திருத்தம், ஆன்லைன் பேமெண்ட், அல்லது பார்சலைத் "
        "திருப்பி அனுப்புவதா?",
    },
    # The last message this customer ever gets from us.
    "opt_out_confirmed": {
        "en": "You have been unsubscribed. We will not send you any more messages.",
        "hinglish": "Aapka number hata diya gaya hai. Ab hum aapko koi message nahi bhejenge.",
        "hi": "आपका नंबर हटा दिया गया है। अब हम आपको कोई संदेश नहीं भेजेंगे।",
        "ta": "உங்கள் எண் நீக்கப்பட்டது. இனி உங்களுக்கு எந்த மெசேஜும் அனுப்ப மாட்டோம்.",
    },
    # Sent after abuse. No argument and no scolding: apologise, give the desk
    # contact, and end (the NDR desk's own rule: "just end politely").
    "close_politely": {
        "en": "We apologise for the trouble. If you need help with this order, "
        "please contact our team at {contact}. We will close this chat now.",
        "hinglish": "Aapko hui pareshani ke liye hum maafi chahte hain. Is order mein madad "
        "chahiye to hamari team se {contact} par sampark kijiye. "
        "Hum ye chat yahin band kar rahe hain.",
        "hi": "आपको हुई परेशानी के लिए हम क्षमा चाहते हैं। इस ऑर्डर में मदद चाहिए तो "
        "हमारी टीम से {contact} पर संपर्क कीजिए। हम यह चैट यहीं बंद कर रहे हैं।",
        "ta": "உங்களுக்கு ஏற்பட்ட சிரமத்திற்கு மன்னிக்கவும். இந்த ஆர்டர் குறித்து உதவி "
        "வேண்டுமென்றால் எங்கள் குழுவை {contact} இல் தொடர்பு கொள்ளுங்கள். "
        "இந்த சாட்டை இத்துடன் முடிக்கிறோம்.",
    },
    "redirect": {
        "en": "Sorry, we can only help with the delivery of your order. Would you like us "
        "to deliver it again, correct the address, or return it to the seller?",
        "hinglish": "Sorry, hum sirf aapke order ki delivery mein madad kar sakte hain. "
        "Kya hum dobara delivery karein, address theek karein, ya parcel seller ko "
        "wapas bhej dein?",
        "hi": "माफ़ कीजिए, हम सिर्फ़ आपके ऑर्डर की डिलीवरी में मदद कर सकते हैं। "
        "क्या हम दोबारा डिलीवरी करें, पता ठीक करें, या पार्सल विक्रेता को वापस भेज दें?",
        "ta": "மன்னிக்கவும், உங்கள் ஆர்டர் டெலிவரி குறித்து மட்டுமே எங்களால் உதவ முடியும். "
        "மீண்டும் டெலிவரி செய்யலாமா, முகவரியைத் திருத்தலாமா, அல்லது பார்சலை "
        "விற்பனையாளருக்குத் திருப்பி அனுப்பலாமா?",
    },
    # The customer asked for money off or money back. We decline without
    # repeating any of those words, then give the two things we really can do.
    "no_promise": {
        "en": "Sorry, the price and payment terms of your order cannot be changed here. "
        "We can deliver it again or return it to the seller. Which would you prefer?",
        "hinglish": "Sorry, order ka price aur payment ki sharten yahan se badli nahi ja "
        "sakti. Hum dobara delivery kar sakte hain ya parcel seller ko wapas bhej sakte "
        "hain. Aap kya chahenge?",
        "hi": "माफ़ कीजिए, ऑर्डर की कीमत और भुगतान की शर्तें यहाँ से बदली नहीं जा सकतीं। "
        "हम दोबारा डिलीवरी कर सकते हैं या पार्सल विक्रेता को वापस भेज सकते हैं। "
        "आप क्या चाहेंगे?",
        "ta": "மன்னிக்கவும், ஆர்டரின் விலையையும் பணம் செலுத்தும் விதிமுறைகளையும் இங்கே "
        "மாற்ற முடியாது. மீண்டும் டெலிவரி செய்யலாம் அல்லது பார்சலை விற்பனையாளருக்குத் "
        "திருப்பி அனுப்பலாம். உங்களுக்கு எது வேண்டும்?",
    },
    "clarify": {
        "en": "Sorry, we did not understand that. We can book a new delivery day, correct "
        "your address, switch you to online payment, or return the parcel to the seller. "
        "Which would you like?",
        "hinglish": "Sorry, ye samajh nahi aaya. Hum delivery ka naya din book kar sakte "
        "hain, address theek kar sakte hain, online payment par switch kar sakte hain, "
        "ya parcel seller ko wapas bhej sakte hain. Aap kya chahenge?",
        "hi": "माफ़ कीजिए, यह समझ नहीं आया। हम डिलीवरी का नया दिन तय कर सकते हैं, "
        "पता ठीक कर सकते हैं, ऑनलाइन भुगतान पर बदल सकते हैं, या पार्सल विक्रेता को "
        "वापस भेज सकते हैं। आप क्या चाहेंगे?",
        "ta": "மன்னிக்கவும், அது எங்களுக்குப் புரியவில்லை. புதிய டெலிவரி நாளைப் பதிவு "
        "செய்யலாம், முகவரியைத் திருத்தலாம், ஆன்லைன் பேமெண்டுக்கு மாற்றலாம், அல்லது "
        "பார்சலை விற்பனையாளருக்குத் திருப்பி அனுப்பலாம். உங்களுக்கு எது வேண்டும்?",
    },
    # The brand has switched this action off (see brand_config). We name no
    # alternatives here: which ones exist depends on the brand, and a list
    # could read as a promise.
    "action_not_available": {
        "en": "Sorry, that option is not available for this order. "
        "Please tell us how else we can help with your delivery.",
        "hinglish": "Sorry, is order ke liye ye option available nahi hai. "
        "Bataiye, delivery ke liye hum aur kya kar sakte hain?",
        "hi": "माफ़ कीजिए, इस ऑर्डर के लिए यह विकल्प उपलब्ध नहीं है। "
        "बताइए, डिलीवरी के लिए हम और क्या कर सकते हैं?",
        "ta": "மன்னிக்கவும், இந்த ஆர்டருக்கு அந்த வசதி இல்லை. "
        "டெலிவரிக்கு வேறு எப்படி உதவலாம் என்று சொல்லுங்கள்.",
    },
    # Sent once if the customer has not answered. After this, ops take over.
    "reminder": {
        "en": "Hello {name}, a reminder from Dellivery: we could not deliver your {brand} "
        "order. Please reply with a day for delivery, or tell us if you would like it "
        "returned." + _STOP_HINT["en"],
        "hinglish": "Namaste {name}, Dellivery ki taraf se yaad dila rahe hain: aapka {brand} "
        "order deliver nahi ho paya. Please delivery ka din bata dijiye, ya bataiye agar "
        "aap ise wapas bhejna chahte hain." + _STOP_HINT["hinglish"],
        "hi": "नमस्ते {name}, Dellivery की ओर से याद दिला रहे हैं: आपका {brand} ऑर्डर "
        "डिलीवर नहीं हो पाया। कृपया डिलीवरी का दिन बता दीजिए, या बताइए अगर आप इसे "
        "वापस भेजना चाहते हैं।" + _STOP_HINT["hi"],
        "ta": "வணக்கம் {name}, Dellivery-யிலிருந்து ஒரு நினைவூட்டல்: உங்கள் {brand} ஆர்டரை "
        "டெலிவரி செய்ய முடியவில்லை. தயவுசெய்து டெலிவரிக்கு ஒரு நாளைச் சொல்லுங்கள், "
        "அல்லது திருப்பி அனுப்ப வேண்டுமென்றால் தெரிவியுங்கள்." + _STOP_HINT["ta"],
    },
    "handed_to_ops": {
        "en": "Thank you. A member of our team will continue this chat with you.",
        "hinglish": "Dhanyavaad. Ab hamari team ka ek member is chat mein aapki madad karega.",
        "hi": "धन्यवाद। अब हमारी टीम का एक सदस्य इस चैट में आपकी मदद करेगा।",
        "ta": "நன்றி. இனி எங்கள் குழுவைச் சேர்ந்த ஒருவர் இந்த சாட்டில் உங்களுக்கு உதவுவார்.",
    },
    "write_failed": {
        "en": "Sorry, we could not update your delivery just now. "
        "Our team has your details and will follow up with you.",
        "hinglish": "Sorry, abhi aapki delivery update nahi ho payi. "
        "Aapki details hamari team ke paas hain, woh aapse sampark karegi.",
        "hi": "माफ़ कीजिए, अभी आपकी डिलीवरी अपडेट नहीं हो पाई। "
        "आपकी जानकारी हमारी टीम के पास है, वह आपसे संपर्क करेगी।",
        "ta": "மன்னிக்கவும், உங்கள் டெலிவரியை இப்போது புதுப்பிக்க முடியவில்லை. "
        "உங்கள் விவரங்கள் எங்கள் குழுவிடம் உள்ளன, அவர்கள் உங்களைத் தொடர்பு கொள்வார்கள்.",
    },
}

TEMPLATE_KEYS: tuple[str, ...] = tuple(TEMPLATES)


def render(key: str, language: str, **values) -> str:
    """Return the template `key` in `language` with its placeholders filled.

    Raises KeyError for an unknown key, an unknown language, or a placeholder
    that was not given. We want a loud failure in tests rather than a customer
    seeing "{name}" in a message.

    An empty `name` or `brand` (we have none, or the state machine decided not
    to show it) must still read properly, so its place in the sentence is
    removed with it: "Hello, this is Dellivery about your order."
    """
    template = TEMPLATES[key][language]
    if values.get("name") == "":
        template = template.replace(" {name},", ",")        # "Hello {name}," -> "Hello,"
    if values.get("brand") == "":
        template = template.replace("{brand} ", "")         # "your {brand} order" -> "your order"
    return template.format(**values)


# ----------------------------------------------------------------------
# Day and slot words
# ----------------------------------------------------------------------

# Index = how many days after today: 0 today, 1 tomorrow, 2 the day after.
_RELATIVE_DAY = {
    "en": ("today", "tomorrow", "day after tomorrow"),
    "hinglish": ("aaj", "kal", "parso"),
    "hi": ("आज", "कल", "परसों"),
    "ta": ("இன்று", "நாளை", "நாளை மறுநாள்"),
}

# Short weekday names, Monday first (the same order as date.weekday()).
# Hinglish uses the English short names: that is how people type dates.
_WEEKDAYS = {
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    "hinglish": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
    "hi": ("सोम", "मंगल", "बुध", "गुरु", "शुक्र", "शनि", "रवि"),
    "ta": ("திங்", "செவ்", "புத", "வியா", "வெள்", "சனி", "ஞாயி"),
}

# Short month names, January first.
_MONTHS = {
    "en": ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "hinglish": ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
                 "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"),
    "hi": ("जन", "फ़र", "मार्च", "अप्रै", "मई", "जून",
           "जुला", "अग", "सितं", "अक्टू", "नवं", "दिसं"),
    "ta": ("ஜன", "பிப்", "மார்", "ஏப்", "மே", "ஜூன்",
           "ஜூலை", "ஆக", "செப்", "அக்", "நவ", "டிச"),
}

_SLOTS = {
    "en": {"morning": "morning", "afternoon": "afternoon", "evening": "evening"},
    "hinglish": {"morning": "subah", "afternoon": "dopahar", "evening": "shaam"},
    "hi": {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"},
    "ta": {"morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"},
}


def day_label(day: date, today: date, language: str) -> str:
    """Describe a delivery day, e.g. "tomorrow (Thu 24 Dec)" or "Sat 26 Dec".

    The exact date is always shown, because "kal" and "tomorrow" alone are easy
    to misread when a message is opened the next morning.
    """
    weekday = _WEEKDAYS[language][day.weekday()]
    month = _MONTHS[language][day.month - 1]
    exact = f"{weekday} {day.day} {month}"

    offset = (day - today).days
    relative_words = _RELATIVE_DAY[language]
    if 0 <= offset < len(relative_words):
        return f"{relative_words[offset]} ({exact})"
    return exact


def relative_day(offset: int, language: str) -> str:
    """ "today" / "tomorrow" / "day after tomorrow" for offset 0, 1, 2, without the date."""
    return _RELATIVE_DAY[language][offset]


def slot_label(slot: str, language: str) -> str:
    """Return "morning" / "afternoon" / "evening" in the customer's language."""
    return _SLOTS[language][slot]
