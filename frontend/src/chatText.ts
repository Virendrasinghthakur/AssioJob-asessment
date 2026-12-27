// The fixed words around the customer's chat, in the four chat languages.
// The messages themselves come from the server (backend/app/agent/templates.py).

import type { Language } from "./api";

interface ChatText {
  placeholder: string;
  turnedOff: string; // the input after an opt-out
  ended: string;
  endedOptedOut: string;
  notSent: string;
  tooLong: string; // the server refused the text itself, so sending it again cannot work
  tooMany: string; // more messages in a minute than the server allows
  send: string;
  message: string;
  quickReplies: string;
  writing: string;
  sending: string;
  supportTeam: string;
  deliveredBy: string;
}

export const CHAT_TEXT: Record<Language, ChatText> = {
  en: {
    placeholder: "Type a message",
    turnedOff: "Messaging is turned off",
    ended: "This conversation has ended. Thank you.",
    endedOptedOut: "This conversation has ended. You will not receive any more messages.",
    notSent: "Message not sent. Please try again.",
    tooLong: "Message not sent. Please write a shorter message.",
    tooMany: "Message not sent. Please wait a minute and try again.",
    send: "Send",
    message: "Message",
    quickReplies: "Quick replies",
    writing: "Writing a reply",
    sending: "Sending…",
    supportTeam: "Support team",
    deliveredBy: "Delivered by Dellivery",
  },
  hinglish: {
    placeholder: "Message likhiye",
    turnedOff: "Messages band hain",
    ended: "Ye baatcheet khatam ho gayi hai. Dhanyavaad.",
    endedOptedOut: "Ye baatcheet khatam ho gayi hai. Ab aapko koi message nahi aayega.",
    notSent: "Message nahi gaya. Please dobara koshish kijiye.",
    tooLong: "Message nahi gaya. Please chhota message likhiye.",
    tooMany: "Message nahi gaya. Please ek minute ruk kar dobara bhejiye.",
    send: "Bhejiye",
    message: "Message",
    quickReplies: "Turant jawab",
    writing: "Jawab likha ja raha hai",
    sending: "Bhej rahe hain…",
    supportTeam: "Support team",
    deliveredBy: "Delivery: Dellivery",
  },
  hi: {
    placeholder: "संदेश लिखिए",
    turnedOff: "संदेश बंद हैं",
    ended: "यह बातचीत समाप्त हो गई है। धन्यवाद।",
    endedOptedOut: "यह बातचीत समाप्त हो गई है। अब आपको कोई संदेश नहीं आएगा।",
    notSent: "संदेश नहीं गया। कृपया दोबारा कोशिश कीजिए।",
    tooLong: "संदेश नहीं गया। कृपया छोटा संदेश लिखिए।",
    tooMany: "संदेश नहीं गया। कृपया एक मिनट रुककर दोबारा भेजिए।",
    send: "भेजिए",
    message: "संदेश",
    quickReplies: "तुरंत जवाब",
    writing: "जवाब लिखा जा रहा है",
    sending: "भेज रहे हैं…",
    supportTeam: "सहायता टीम",
    deliveredBy: "डिलीवरी: Dellivery",
  },
  ta: {
    placeholder: "செய்தியை எழுதுங்கள்",
    turnedOff: "செய்திகள் நிறுத்தப்பட்டுள்ளன",
    ended: "இந்த உரையாடல் முடிந்தது. நன்றி.",
    endedOptedOut: "இந்த உரையாடல் முடிந்தது. இனி உங்களுக்குச் செய்திகள் வராது.",
    notSent: "செய்தி அனுப்பப்படவில்லை. மீண்டும் முயற்சி செய்யுங்கள்.",
    tooLong: "செய்தி அனுப்பப்படவில்லை. சுருக்கமாக எழுதுங்கள்.",
    tooMany: "செய்தி அனுப்பப்படவில்லை. ஒரு நிமிடம் கழித்து மீண்டும் அனுப்புங்கள்.",
    send: "அனுப்பு",
    message: "செய்தி",
    quickReplies: "விரைவு பதில்கள்",
    writing: "பதில் எழுதப்படுகிறது",
    sending: "அனுப்பப்படுகிறது…",
    supportTeam: "உதவிக் குழு",
    deliveredBy: "டெலிவரி: Dellivery",
  },
};

/** Tells the browser and screen readers which language the page is in. */
export const HTML_LANG: Record<Language, string> = { en: "en", hinglish: "hi-Latn", hi: "hi", ta: "ta" };
