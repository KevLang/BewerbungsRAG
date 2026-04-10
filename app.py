import streamlit as st
import os
import uuid
from src.ingestion import run_batch_ingestion
from src.agent import answer_user_question
from src.database import init_db, save_chat_message, get_chat_history, list_chat_sessions

st.set_page_config(page_title="Tendermanagement Agent", layout="wide")
init_db()

if "session_id" not in st.session_state:
    st.session_state.session_id = str(uuid.uuid4())
if "loaded_session_id" not in st.session_state:
    st.session_state.loaded_session_id = None
if "messages" not in st.session_state:
    st.session_state.messages = []


def _load_messages_for_session(session_id: str):
    history = get_chat_history(session_id)
    ui_messages = []
    for msg in history:
        role = "assistant" if msg.type == "ai" else "user"
        ui_messages.append({"role": role, "content": msg.content})
    return ui_messages

# Sidebar für Admin-Aufgaben
with st.sidebar:
    st.subheader("ChatMemory")

    sessions = list_chat_sessions(limit=30)
    options = ["Aktueller Chat"]
    option_to_session = {}
    for s in sessions:
        session_id = s["session_id"]
        last_at = s.get("last_at")
        ts = last_at.strftime("%Y-%m-%d %H:%M") if last_at else "ohne Zeit"
        preview = (s.get("preview") or "").replace("\n", " ").strip()
        if len(preview) > 60:
            preview = preview[:57] + "..."
        label = f"{ts} | {preview or '(leer)'} [{session_id[:8]}]"
        options.append(label)
        option_to_session[label] = session_id

    default_index = 0
    for idx, label in enumerate(options[1:], start=1):
        if option_to_session[label] == st.session_state.session_id:
            default_index = idx
            break

    selected = st.selectbox("Konversation fortsetzen", options=options, index=default_index)
    if selected != "Aktueller Chat":
        selected_session = option_to_session[selected]
        if selected_session != st.session_state.session_id:
            st.session_state.session_id = selected_session
            st.session_state.loaded_session_id = None
            st.rerun()

    if st.button("➕ Neuen Chat starten"):
        st.session_state.session_id = str(uuid.uuid4())
        st.session_state.loaded_session_id = None
        st.rerun()

    st.caption(f"Aktive Session: {st.session_state.session_id[:8]}...")

    st.title("🛠 Admin-Bereich")
    data_dir = "data"
    os.makedirs(data_dir, exist_ok=True)
    existing_files = sorted(
        [f for f in os.listdir(data_dir) if os.path.isfile(os.path.join(data_dir, f))]
    )

    st.markdown("**Bereits hochgeladene Dateien**")
    if existing_files:
        st.write("\n".join([f"- {f}" for f in existing_files]))
    else:
        st.caption("Noch keine Dateien im Datenordner vorhanden.")

    uploaded_files = st.file_uploader("Neue Dokumente hochladen", accept_multiple_files=True)
    
    if st.button("🚀 Batch Job starten"):
        if uploaded_files:
            for f in uploaded_files:
                with open(os.path.join("data", f.name), "wb") as buffer:
                    buffer.write(f.getbuffer())

        files_for_ingestion = [
            f for f in os.listdir(data_dir) if os.path.isfile(os.path.join(data_dir, f))
        ]
        if files_for_ingestion:
            with st.spinner("Indexing läuft..."):
                stats = run_batch_ingestion()
                st.success("Batch abgeschlossen!")
                st.write(stats)
        else:
            st.warning("Keine Dateien vorhanden. Bitte zuerst Dateien hochladen.")

# Bei Neustart aus persistenter DB-History wiederherstellen.
if st.session_state.loaded_session_id != st.session_state.session_id:
    st.session_state.messages = _load_messages_for_session(st.session_state.session_id)
    st.session_state.loaded_session_id = st.session_state.session_id

# Hauptbereich: Chat
st.title("Tendermanagement Agent")
st.info(
    "Der Agent unterstützt Sales und Presales im Ausschreibungsprozess und beantwortet Fragen zu aktuellen "
    "Ausschreibungen auf Basis historischer Ausschreibungsdaten (hybride Suche aus Vektor-RAG und SQL)."
)
st.warning(
    "Hinweis: Die Antworten sind KI-gestützt und können unvollständig oder fehlerhaft sein. "
    "Bitte prüfen Sie Ergebnisse immer fachlich, rechtlich und kaufmännisch vor der Verwendung."
)

for m in st.session_state.messages:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])

if prompt := st.chat_input("Frage zu den Daten stellen..."):
    st.session_state.messages.append({"role": "user", "content": prompt})
    save_chat_message(st.session_state.session_id, "user", prompt)

    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        history_before = get_chat_history(st.session_state.session_id)
        answer = answer_user_question(prompt, history_before)
        st.markdown(answer)
        st.session_state.messages.append({"role": "assistant", "content": answer})
        save_chat_message(st.session_state.session_id, "ai", answer)