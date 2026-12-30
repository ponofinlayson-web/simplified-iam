import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';
import en from './locales/en.json';

// UI chrome only. Seeded data, catalog descriptions, audit detail payloads and backend error
// strings are data, not UI, and are intentionally never translated through here.
export const SUPPORTED_LANGUAGES = [
  { code: 'en', label: 'English' },
] as const;

export type LanguageCode = (typeof SUPPORTED_LANGUAGES)[number]['code'];

void i18n.use(initReactI18next).init({
  resources: {
    en: { translation: en },
  },
  lng: 'en',
  fallbackLng: 'en',
  supportedLngs: SUPPORTED_LANGUAGES.map((item) => item.code),
  interpolation: { escapeValue: false },
  returnNull: false,
});

export default i18n;
