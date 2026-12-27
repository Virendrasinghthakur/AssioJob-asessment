// In-memory sample data, used only when VITE_API_BASE=mock.
// It lets the UI be seen without a backend. Safe to delete together with the
// `IS_MOCK` branches in api.ts.

import type {
  ChatReply,
  BrandConfig,
  BrandSettings,
  ChatView,
  ConversationDetail,
  ConversationList,
  ConversationState,
  ConversationSummary,
  DeskOutcome,
  Invite,
  Language,
  ListFilters,
  Message,
  Metrics,
  Outcome,
  ReasonCode,
  Sender,
  Shipment,
  TimelineEvent,
  TmsWrite,
} from "./api";

interface MockConversation {
  summary: ConversationSummary;
  shipment: Shipment;
  messages: Message[];
  timeline: TimelineEvent[];
  tms_writes: TmsWrite[];
}

let nextId = 1;
const newId = (prefix: string) => `${prefix}-${nextId++}`;
const minutesAgo = (minutes: number) => new Date(Date.now() - minutes * 60_000).toISOString();
const delay = <T>(value: T): Promise<T> => new Promise((resolve) => setTimeout(() => resolve(value), 250));

interface Seed {
  name: string;
  phoneLast4: string;
  brand: string;
  city: string;
  pincode: string;
  line1: string;
  reason: ReasonCode;
  language: Language;
  state: ConversationState;
  outcome: Outcome | null;
  takeover?: boolean;
  cod: number;
  startedMinutesAgo: number;
  chat: [Sender, string][];
  writes?: [action: string, status: string, attempts: number, error: string | null][];
}

const SEEDS: Seed[] = [
  {
    name: "Kavya Sharma", phoneLast4: "1521", brand: "Wakefit", city: "Mumbai", pincode: "400013", line1: "108, Civil Lines",
    reason: "CUSTOMER_NOT_REACHABLE", language: "en", state: "closed", outcome: "reattempt", cod: 399, startedMinutesAgo: 95,
    chat: [
      ["agent", "Hi Kavya, this is Dellivery, delivering your Wakefit order. Our courier could not reach you today. When should we try again?"],
      ["customer", "Tomorrow evening please"],
      ["agent", "To confirm: we will deliver tomorrow (Thu 24 Dec) in the evening. Is that right?"],
      ["customer", "Yes"],
      ["agent", "Done. Your delivery is booked for tomorrow (Thu 24 Dec), evening. Thank you!"],
    ],
    writes: [["reattempt", "done", 2, null]],
  },
  {
    name: "Rohit Verma", phoneLast4: "8840", brand: "Plum", city: "Delhi", pincode: "110034", line1: "B-42, Pitampura",
    reason: "FUTURE_DELIVERY_REQUESTED", language: "hinglish", state: "awaiting_confirmation", outcome: null, cod: 749, startedMinutesAgo: 12,
    chat: [
      ["agent", "Namaste Rohit ji, Dellivery se. Aapka Plum order aaj deliver nahi ho paya. Kis din aur kis time bhejein?"],
      ["customer", "parso subah bhej do"],
      ["agent", "Confirm kar dein: parso (Fri 25 Dec) subah delivery. Theek hai?"],
    ],
  },
  {
    name: "सुनीता देवी", phoneLast4: "3307", brand: "Mamaearth", city: "Patna", pincode: "800001", line1: "मकान 14, बोरिंग रोड",
    reason: "ADDRESS_ISSUE", language: "hi", state: "collecting", outcome: null, cod: 520, startedMinutesAgo: 8,
    chat: [
      ["agent", "नमस्ते सुनीता जी, Dellivery से। आपका Mamaearth ऑर्डर आज नहीं पहुँच पाया क्योंकि पता अधूरा था। कृपया मकान नंबर, पास का लैंडमार्क और 6 अंकों का पिनकोड भेजें।"],
      ["customer", "मकान 14, हनुमान मंदिर के पास"],
      ["agent", "धन्यवाद। कृपया 6 अंकों का पिनकोड भी भेजें।"],
    ],
  },
  {
    name: "கார்த்திக் ராஜா", phoneLast4: "6612", brand: "boAt", city: "Chennai", pincode: "600017", line1: "22, தி. நகர்",
    reason: "COD_NOT_READY", language: "ta", state: "closed", outcome: "prepaid", cod: 1299, startedMinutesAgo: 140,
    chat: [
      ["agent", "வணக்கம் கார்த்திக், Dellivery-யிலிருந்து. உங்கள் boAt ஆர்டர் இன்று டெலிவரி ஆகவில்லை. மீண்டும் அனுப்பவா, அல்லது ₹1299 ஆன்லைனில் செலுத்த விரும்புகிறீர்களா?"],
      ["customer", "ஆன்லைனில் கட்டுகிறேன்"],
      ["agent", "உறுதிப்படுத்துங்கள்: ₹1299 ஆன்லைனில் செலுத்துகிறீர்கள். சரியா?"],
      ["customer", "சரி"],
      ["agent", "நன்றி. பணம் செலுத்தும் இணைப்பு: https://pay.example/DLV1003"],
    ],
    writes: [["payment-mode", "done", 1, null]],
  },
  {
    name: "Imran Khan", phoneLast4: "9045", brand: "Bewakoof", city: "Lucknow", pincode: "226010", line1: "3/117, Gomti Nagar",
    reason: "CUSTOMER_REFUSED", language: "hinglish", state: "handed_to_ops", outcome: null, cod: 899, startedMinutesAgo: 34,
    chat: [
      ["agent", "Namaste Imran ji, Dellivery se. Aapka Bewakoof order courier ko wapas kar diya gaya. Dobara deliver karein ya seller ko return kar dein?"],
      ["customer", "10% discount do to le lunga"],
      ["agent", "Maaf kijiye, hum price ya terms nahi badal sakte. Hum dobara deliver kar sakte hain ya order return kar sakte hain."],
      ["customer", "manager se baat karao"],
      ["agent", "Theek hai, hamari team ka ek member aapse yahin baat karega."],
    ],
  },
  {
    name: "Meena Iyer", phoneLast4: "2278", brand: "Sugar Cosmetics", city: "Coimbatore", pincode: "641002", line1: "7, RS Puram",
    reason: "ADDRESS_ISSUE", language: "en", state: "collecting", outcome: null, takeover: true, cod: 650, startedMinutesAgo: 22,
    chat: [
      ["agent", "Hi Meena, this is Dellivery, delivering your Sugar Cosmetics order. The courier could not find the address. Please share your house number, a landmark and your 6-digit pincode."],
      ["customer", "I already gave the address twice. Why is this so hard?"],
      ["ops", "Hi Meena, this is Fatima from the Dellivery support team. Sorry for the trouble. I can fix it right now: which landmark is closest to you?"],
    ],
  },
  {
    name: "Arjun Nair", phoneLast4: "7710", brand: "Wakefit", city: "Bengaluru", pincode: "560034", line1: "Flat 5C, Koramangala 4th Block",
    reason: "CUSTOMER_NOT_REACHABLE", language: "en", state: "opted_out", outcome: "opt_out", cod: 2199, startedMinutesAgo: 60,
    chat: [
      ["agent", "Hi Arjun, this is Dellivery, delivering your Wakefit order. Our courier could not reach you today. When should we try again?"],
      ["customer", "STOP"],
      ["agent", "Understood. You will not receive any more messages from us."],
    ],
    writes: [["opt-out", "done", 1, null]],
  },
  {
    name: "पूजा यादव", phoneLast4: "4419", brand: "Lenskart", city: "Varanasi", pincode: "221005", line1: "लंका, बी.एच.यू. गेट के पास",
    reason: "CUSTOMER_REFUSED", language: "hi", state: "closed", outcome: "rto", cod: 1450, startedMinutesAgo: 200,
    chat: [
      ["agent", "नमस्ते पूजा जी, Dellivery से। आपका Lenskart ऑर्डर आज वापस कर दिया गया। दोबारा भेजें या विक्रेता को लौटा दें?"],
      ["customer", "मैंने यह ऑर्डर किया ही नहीं"],
      ["agent", "पुष्टि करें: हम यह ऑर्डर रद्द करके विक्रेता को लौटा दें। ठीक है?"],
      ["customer", "हाँ"],
      ["agent", "ठीक है, ऑर्डर विक्रेता को लौटाया जा रहा है। धन्यवाद।"],
    ],
    writes: [["rto", "done", 1, null]],
  },
  {
    name: "செல்வி முருகன்", phoneLast4: "5083", brand: "Plum", city: "Madurai", pincode: "625001", line1: "45, மேல மாசி வீதி",
    reason: "FUTURE_DELIVERY_REQUESTED", language: "ta", state: "opened", outcome: null, cod: 480, startedMinutesAgo: 3,
    chat: [
      ["agent", "வணக்கம் செல்வி, Dellivery-யிலிருந்து. உங்கள் Plum ஆர்டரை எந்த நாளில், எந்த நேரத்தில் (காலை / மதியம் / மாலை) அனுப்பலாம்?"],
    ],
  },
  {
    name: "Deepak Gupta", phoneLast4: "1196", brand: "boAt", city: "Jaipur", pincode: "302017", line1: "Plot 88, Malviya Nagar",
    reason: "ADDRESS_ISSUE", language: "hinglish", state: "handed_to_ops", outcome: null, cod: 1799, startedMinutesAgo: 48,
    chat: [
      ["agent", "Namaste Deepak ji, Dellivery se. Address adhoora tha. Kripya house number, landmark aur 6 digit ka pincode bhejein."],
      ["customer", "Plot 88, Gaurav Tower ke paas, 302017"],
      ["agent", "Confirm kar dein: Plot 88, Gaurav Tower ke paas, 302017. Theek hai?"],
      ["customer", "haan"],
      ["agent", "Abhi update nahi ho paya. Hamari team aapse jald sampark karegi."],
    ],
    writes: [["address", "failed", 4, "UNAVAILABLE"]],
  },
  {
    name: "Priya Menon", phoneLast4: "6630", brand: "Mamaearth", city: "Kochi", pincode: "682016", line1: "12B, MG Road",
    reason: "COD_NOT_READY", language: "en", state: "closed", outcome: "close_politely", cod: 310, startedMinutesAgo: 260,
    chat: [
      ["agent", "Hi Priya, this is Dellivery, delivering your Mamaearth order. We can deliver again, or you can pay ₹310 online. Which do you prefer?"],
      ["customer", "stop wasting my time you idiots"],
      ["agent", "We are sorry for the trouble. If you need help later, please write to our support desk. Have a good day."],
    ],
  },
  {
    name: "Ramesh Yadav", phoneLast4: "8271", brand: "Bewakoof", city: "Kanpur", pincode: "208001", line1: "56, Mall Road",
    reason: "CUSTOMER_NOT_REACHABLE", language: "hinglish", state: "handed_to_ops", outcome: "no_reply", cod: 599, startedMinutesAgo: 320,
    chat: [
      ["agent", "Namaste Ramesh ji, Dellivery se. Aaj courier aapse sampark nahi kar paya. Dobara kab deliver karein?"],
      ["agent", "Ramesh ji, aapka Bewakoof order abhi bhi hamare paas hai. Kripya batayein kab deliver karein."],
    ],
  },
  {
    name: "Anita Desai", phoneLast4: "3952", brand: "Lenskart", city: "Pune", pincode: "411004", line1: "9, Prabhat Road",
    reason: "ADDRESS_ISSUE", language: "en", state: "closed", outcome: "address_update", cod: 990, startedMinutesAgo: 180,
    chat: [
      ["agent", "Hi Anita, this is Dellivery, delivering your Lenskart order. The courier could not find the address. Please share your house number, a landmark and your 6-digit pincode."],
      ["customer", "9 Prabhat Road, lane 4, opposite Kamla Nehru Park, 411004"],
      ["agent", "To confirm: 9 Prabhat Road, lane 4; landmark opposite Kamla Nehru Park; pincode 411004. Is that right?"],
      ["customer", "yes correct"],
      ["agent", "Thank you. The address is updated and we will deliver on the next run."],
    ],
    writes: [["address", "done", 1, null]],
  },
];

function build(seed: Seed, index: number): MockConversation {
  const id = `conv-${1000 + index}`;
  const awb = `DLVMOCK${100000 + index}`;
  const phone = `******${seed.phoneLast4}`;
  // Spread the messages evenly from the start time to a few minutes before "now".
  const step = Math.max(1, Math.floor(seed.startedMinutesAgo / (seed.chat.length + 1)));
  const messages: Message[] = seed.chat.map(([sender, text], i) => ({
    id: `${id}-m${i}`,
    sender,
    text,
    created_at: minutesAgo(seed.startedMinutesAgo - i * step),
  }));
  const last = messages[messages.length - 1];
  const resolved = seed.outcome !== null && seed.state !== "handed_to_ops";

  const timeline: TimelineEvent[] = [
    { id: `${id}-t0`, type: "ndr_received", detail: { reason_code: seed.reason, attempt_no: 1 }, created_at: minutesAgo(seed.startedMinutesAgo + 4) },
    { id: `${id}-t1`, type: "message_sent", detail: { template: `opening_${seed.reason}` }, created_at: minutesAgo(seed.startedMinutesAgo) },
  ];
  if (seed.chat.some(([sender]) => sender === "customer")) {
    timeline.push({ id: `${id}-t2`, type: "message_received", detail: null, created_at: messages[1].created_at });
  }
  if (seed.outcome === "no_reply") {
    timeline.push({ id: `${id}-t3`, type: "reminder_sent", detail: null, created_at: last.created_at });
  }
  const tms_writes: TmsWrite[] = (seed.writes ?? []).map(([action, status, attempts, error_code]) => {
    timeline.push({
      id: `${id}-tw-${action}`,
      type: status === "done" ? "tms_write_done" : "tms_write_failed",
      detail: { action, ...(error_code ? { error_code } : {}) },
      created_at: last.created_at,
    });
    return { id: `${id}-w-${action}`, action, status, payload: { awb }, attempts, error_code, updated_at: last.created_at };
  });
  if (seed.state === "handed_to_ops") {
    timeline.push({ id: `${id}-t4`, type: "handed_to_ops", detail: { reason: seed.outcome ?? "write_failed" }, created_at: last.created_at });
  }
  if (seed.takeover) {
    timeline.push({ id: `${id}-t5`, type: "human_takeover", detail: null, created_at: last.created_at });
  }

  return {
    summary: {
      id, awb, brand: seed.brand, reason_code: seed.reason, state: seed.state, outcome: seed.outcome,
      language: seed.language, human_takeover: seed.takeover ?? false, opted_out: seed.state === "opted_out",
      customer_name: seed.name, customer_phone_masked: phone, city: seed.city,
      last_message: last.text, last_message_at: last.created_at,
      created_at: minutesAgo(seed.startedMinutesAgo), resolved_at: resolved ? last.created_at : null,
    },
    shipment: {
      awb, brand: seed.brand, reason_code: seed.reason, payment_mode: seed.outcome === "prepaid" ? "PREPAID" : "COD",
      cod_amount: seed.cod, address_line1: seed.line1, landmark: null, city: seed.city, pincode: seed.pincode,
      customer_name: seed.name, customer_phone_masked: phone,
    },
    messages, timeline, tms_writes,
  };
}

// The PURE mark lets a production build leave this whole file out: nothing there uses it.
const store: MockConversation[] = /* @__PURE__ */ SEEDS.map(build);

function find(id: string): MockConversation {
  const found = store.find((c) => c.summary.id === id);
  if (!found) throw new Error("Conversation not found");
  return found;
}

function addMessage(conversation: MockConversation, sender: Sender, text: string): Message {
  const message: Message = { id: newId("msg"), sender, text, created_at: new Date().toISOString() };
  conversation.messages.push(message);
  conversation.summary.last_message = text;
  conversation.summary.last_message_at = message.created_at;
  return message;
}

// ---------- Mock endpoints (same shapes as the real API) ----------

export function getChat(id: string): Promise<ChatView> {
  const c = find(id);
  return delay({
    conversation_id: id, state: c.summary.state, language: c.summary.language, brand: c.summary.brand,
    messages: [...c.messages], quick_replies: [],
  });
}

export function sendChatMessage(id: string, text: string): Promise<ChatReply> {
  const c = find(id);
  addMessage(c, "customer", text);
  // A canned reply is enough to exercise the UI; the real agent lives in the backend.
  if (c.summary.human_takeover || c.summary.state === "opted_out") {
    return delay({ messages: [], state: c.summary.state, quick_replies: [] });
  }
  if (text.trim().toUpperCase() === "STOP") {
    c.summary.state = "opted_out";
    c.summary.opted_out = true;
    c.summary.outcome = "opt_out";
    return delay({ messages: [addMessage(c, "agent", "Understood. You will not receive any more messages from us.")], state: c.summary.state, quick_replies: [] });
  }
  if (c.summary.state === "opened") c.summary.state = "collecting";
  return delay({ messages: [addMessage(c, "agent", "(Mock agent) Thanks, noted. This is sample data, so nothing was written to the TMS.")], state: c.summary.state, quick_replies: ["Yes", "No"] });
}

export function listConversations(filters: ListFilters): Promise<ConversationList> {
  const q = (filters.q ?? "").toLowerCase();
  const brand = (filters.brand ?? "").toLowerCase();
  const matches = store
    .map((c) => c.summary)
    .filter((s) => !filters.outcome || s.outcome === filters.outcome)
    .filter((s) => {
      const needsPerson = !s.opted_out && (s.state === "handed_to_ops" || s.human_takeover);
      if (filters.view === "needs_person") return needsPerson;
      if (filters.view === "in_progress") return !needsPerson && s.state !== "closed" && s.state !== "opted_out";
      if (filters.view === "rescued") return ["reattempt", "address_update", "prepaid"].includes(s.outcome ?? "");
      return true;
    })
    .filter((s) => !filters.state || s.state === filters.state)
    .filter((s) => !filters.reason_code || s.reason_code === filters.reason_code)
    .filter((s) => !filters.language || s.language === filters.language)
    .filter((s) => !brand || s.brand.toLowerCase().includes(brand))
    .filter((s) => !q || [s.customer_name, s.awb, s.city, s.brand].some((v) => v.toLowerCase().includes(q)))
    .sort((a, b) => (b.last_message_at ?? b.created_at).localeCompare(a.last_message_at ?? a.created_at));
  const page = filters.page ?? 1;
  const per_page = filters.per_page ?? 20;
  const data = matches.slice((page - 1) * per_page, page * per_page).map((s) => ({ ...s }));
  return delay({ data, total: matches.length, page, per_page });
}

export function getConversation(id: string): Promise<ConversationDetail> {
  const c = find(id);
  return delay({
    conversation: { ...c.summary }, shipment: c.shipment,
    messages: [...c.messages], timeline: [...c.timeline], tms_writes: [...c.tms_writes],
  });
}

export function setTakeover(id: string, on: boolean): Promise<ConversationSummary> {
  const c = find(id);
  c.summary.human_takeover = on;
  c.timeline.push({ id: newId("evt"), type: on ? "human_takeover" : "human_release", detail: null, created_at: new Date().toISOString() });
  return delay({ ...c.summary });
}

export function resolveConversation(id: string, outcome: DeskOutcome, note: string): Promise<ConversationSummary> {
  const c = find(id);
  const now = new Date().toISOString();
  Object.assign(c.summary, { state: "closed", outcome, resolved_at: now, human_takeover: false });
  c.timeline.push({ id: newId("evt"), type: "ops_resolved", detail: { outcome, ...(note ? { note } : {}) }, created_at: now });
  return delay({ ...c.summary });
}

export function sendOpsMessage(id: string, text: string): Promise<Message> {
  return delay(addMessage(find(id), "ops", text));
}

export function prepareInvite(id: string): Promise<Invite> {
  const c = find(id);
  const link = `${window.location.origin}/chat/${id}`;
  c.timeline.push({ id: newId("evt"), type: "chat_invite_prepared", detail: null, created_at: new Date().toISOString() });
  return delay({ link, text: `(Mock invite) We could not deliver your ${c.summary.brand} order. Please open this link: ${link}` });
}

const brandConfigs = new Map<string, BrandConfig>();

export function listBrands(): Promise<{ data: string[] }> {
  return delay({ data: [...new Set(store.map((c) => c.summary.brand))].sort() });
}

export function listBrandConfigs(): Promise<{ data: BrandConfig[] }> {
  return delay({ data: [...brandConfigs.values()] });
}

export function saveBrandConfig(brand: string, settings: BrandSettings): Promise<BrandConfig> {
  const saved = { brand, ...settings };
  brandConfigs.set(brand, saved);
  return delay(saved);
}

export function getMetrics(): Promise<Metrics> {
  const all = store.map((c) => c.summary);
  const rescuedOutcomes = ["reattempt", "address_update", "prepaid"];
  const by_outcome: Record<string, number> = {};
  const by_reason: Record<string, number> = {};
  for (const s of all) {
    if (s.outcome) by_outcome[s.outcome] = (by_outcome[s.outcome] ?? 0) + 1;
    by_reason[s.reason_code] = (by_reason[s.reason_code] ?? 0) + 1;
  }
  const resolved = all.filter((s) => s.outcome === "rto" || rescuedOutcomes.includes(s.outcome ?? "")).length;
  const rescued = all.filter((s) => s.outcome && rescuedOutcomes.includes(s.outcome)).length;
  const invited = (c: MockConversation) => c.timeline.some((event) => event.type === "chat_invite_prepared");
  const contactedChats = store.filter((c) => invited(c) || c.messages.some((m) => m.sender === "customer"));
  const rescuedContacted = contactedChats.filter((c) => rescuedOutcomes.includes(c.summary.outcome ?? "")).length;
  return delay({
    total: all.length, chats_opened: all.length, contacted: contactedChats.length, resolved, rescued,
    rescued_pct: Math.round((rescuedContacted / contactedChats.length) * 1000) / 10,
    median_minutes_to_open: 4, opened_within_30_min_pct: 92.3,
    handed_to_ops: all.filter((s) => !s.opted_out && (s.state === "handed_to_ops" || s.human_takeover)).length,
    opted_out: all.filter((s) => s.opted_out).length,
    median_minutes_to_resolve: 14,
    by_outcome, by_reason, cost_per_rescued_inr: 0.42,
  });
}

const OPENINGS: Record<Language, string> = {
  en: "Hi Asha, this is Dellivery, delivering your Plum order. Today's delivery could not be completed. How can we help?",
  hinglish: "Namaste Asha ji, Dellivery se. Aapka Plum order aaj deliver nahi ho paya. Hum kaise madad karein?",
  hi: "नमस्ते आशा जी, Dellivery से। आपका Plum ऑर्डर आज नहीं पहुँच पाया। हम कैसे मदद करें?",
  ta: "வணக்கம் ஆஷா, Dellivery-யிலிருந்து. உங்கள் Plum ஆர்டர் இன்று டெலிவரி ஆகவில்லை. எப்படி உதவலாம்?",
};

export function simulateNdr(reason: ReasonCode, language: Language): Promise<{ conversation_id: string; awb: string }> {
  const conversation = build(
    {
      name: "Asha Rao", phoneLast4: "0042", brand: "Plum", city: "Hyderabad", pincode: "500034", line1: "4-1, Banjara Hills",
      reason, language, state: "opened", outcome: null, cod: 560, startedMinutesAgo: 0,
      chat: [["agent", OPENINGS[language]]],
    },
    store.length,
  );
  store.push(conversation);
  return delay({ conversation_id: conversation.summary.id, awb: conversation.summary.awb });
}
