import logging
import json
import httpx
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type
from config import settings, START, COLLECT_CONTACT, QUESTION, TRANSFER_TO_MANAGER

logger = logging.getLogger(__name__)

KNOWLEDGE_BASE = {
    "какие продукты вы продаете": "Мы предлагаем облачные решения для бизнеса и IT-консалтинг.",
    "что вы продаете": "Мы предлагаем облачные решения для бизнеса и IT-консалтинг.",
    "сколько стоят услуги": "Стоимость зависит от тарифа. Для детального расчёта оставьте заявку менеджеру.",
    "цены": "Стоимость зависит от тарифа. Для детального расчёта оставьте заявку менеджеру.",
    "прайс": "Стоимость зависит от тарифа. Для детального расчёта оставьте заявку менеджеру.",
    "как связаться с поддержкой": "Напишите нам на support@company.ru или вызовите менеджера в чате.",
    "поддержка": "Напишите нам на support@company.ru или вызовите менеджера в чате.",
    "сроки разработки": "Точные сроки зависят от объёма работ. Оставьте заявку — менеджер рассчитает срок под ваш проект.",
    "работаете с юрлицами": "Да, мы работаем как с юридическими, так и с физическими лицами.",
    "гарантия": "Мы предоставляем гарантийное обслуживание. Подробности уточнит менеджер.",
    "скидки": "Для стартапов и долгосрочных проектов действуют индивидуальные условия. Оставьте заявку на расчёт.",
}


def find_in_kb(text: str) -> str | None:
    text_lower = text.lower()
    for question, answer in KNOWLEDGE_BASE.items():
        if question in text_lower:
            return answer
    return None


@retry(
    stop=stop_after_attempt(settings.max_retries),
    wait=wait_exponential(multiplier=1, min=1, max=4),
    retry=retry_if_exception_type((httpx.TimeoutException, httpx.RequestError)),
)
async def ask_gigachat(text: str) -> str | None:
    headers = {
        "Authorization": f"Bearer {settings.gigachat_api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings.gigachat_model,
        "messages": [
            {"role": "system", "content": "Ты — дружелюбный помощник отдела продаж IT-компании. Отвечай кратко и по делу. Если не знаешь точного ответа — не выдумывай, предложи обратиться к менеджеру."},
            {"role": "user", "content": text},
        ],
    }

    proxy_url = settings.proxy_api_url
    proxies = {"all://": proxy_url} if proxy_url else None

    async with httpx.AsyncClient(proxies=proxies, timeout=settings.request_timeout) as client:
        response = await client.post(
            "https://gigachat.devices.sberbank.ru/api/v1/chat/completions",
            headers=headers,
            json=payload,
        )
        response.raise_for_status()
        data = response.json()
        return data["choices"][0]["message"]["content"]


async def send_to_crm(contact_data: dict) -> bool:
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.post(settings.crm_webhook_url, json=contact_data)
            resp.raise_for_status()
            return True
    except Exception as e:
        logger.error("CRM send failed (no PII in log): %s", str(e)[:50])
        return False


def get_initial_state(message: str) -> str:
    text_lower = message.lower()
    contact_keywords = ["хочу заказать", "купить", "записаться", "связаться", "консультация"]
    if any(kw in text_lower for kw in contact_keywords):
        return COLLECT_CONTACT
    return QUESTION


class DialogState:
    def __init__(self, user_id: str):
        self.user_id = user_id
        self.state = START
        self.contact_data: dict = {}

    async def handle_message(self, text: str) -> dict:
        if self.state == START:
            self.state = get_initial_state(text)
            if self.state == COLLECT_CONTACT:
                return {"reply": "Спасибо за интерес! Как вас зовут?", "state": self.state}
            return await self._handle_question(text)

        elif self.state == COLLECT_CONTACT:
            if "name" not in self.contact_data:
                self.contact_data["name"] = text
                return {"reply": "Приятно познакомиться! Укажите ваш телефон или email для связи.", "state": self.state}
            self.contact_data["contact"] = text
            self.contact_data["user_id"] = self.user_id
            sent = await send_to_crm(self.contact_data)
            if sent:
                return {"reply": "Спасибо! Мы передали ваши данные менеджеру. Он свяжется с вами в ближайшее время.", "state": TRANSFER_TO_MANAGER}
            return {"reply": "Произошла ошибка при передаче данных. Пожалуйста, попробуйте позже или позвоните нам.", "state": TRANSFER_TO_MANAGER}

        elif self.state == QUESTION:
            return await self._handle_question(text)

        elif self.state == TRANSFER_TO_MANAGER:
            return {"reply": "Ваш вопрос передан менеджеру. Ожидайте ответа в ближайшее время.", "state": self.state}

        return {"reply": "Здравствуйте! Чем могу помочь?", "state": self.state}

    async def _handle_question(self, text: str) -> dict:
        kb_answer = find_in_kb(text)
        if kb_answer:
            return {"reply": kb_answer, "state": self.state}

        try:
            gigachat_answer = await ask_gigachat(text)
            if gigachat_answer:
                return {"reply": gigachat_answer, "state": self.state}
        except Exception as e:
            logger.warning("GigaChat error for user %s: %s", self.user_id[:4], str(e)[:50])

        return {
            "reply": "Извините, сервис временно недоступен. Хотите, чтобы менеджер перезвонил вам?",
            "state": TRANSFER_TO_MANAGER,
        }
