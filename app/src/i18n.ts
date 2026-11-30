import { useStore } from "./store";

// Основной язык интерфейса — русский. Английский перевод охватывает навигацию и основные элементы.
const en: Record<string, string> = {
  "Новый чат": "New chat",
  "Поиск по чатам": "Search chats",
  "Генерация изображений": "Image generation",
  "Программирование": "Coding",
  "Работа с файлами": "Files",
  "Библиотека нейросетей": "Model library",
  "Мониторинг": "Monitoring",
  "Память": "Memory",
  "Настройки": "Settings",
  "История": "History",
  "Сообщение NeoAI…": "Message NeoAI…",
  "Интернет": "Web",
  "Анализ": "Deep",
  "Отправить": "Send",
  "Остановить": "Stop",
  "Копировать": "Copy",
  "Скопировано": "Copied",
  "Повторить": "Regenerate",
  "Изменить": "Edit",
  "Озвучить": "Speak",
  "Запомнить": "Remember",
  "Сохранить": "Save",
  "Отмена": "Cancel",
  "Удалить": "Delete",
  "Свернуть панель": "Collapse sidebar",
  "Полный экран": "Fullscreen",
};

export function useT() {
  const lang = useStore((s) => s.settings?.language || "ru");
  return (s: string) => (lang === "en" ? en[s] || s : s);
}
