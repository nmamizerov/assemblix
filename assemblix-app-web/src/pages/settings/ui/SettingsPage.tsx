import { useTheme } from "@/shared/lib/theme-context";
import { Button } from "@/shared/ui/button";
import { LanguageSwitcher } from "@/shared/ui/language-switcher";
import { BUNDLED_LANGS } from "@/shared/i18n";
import { useTranslation } from "react-i18next";
import { ChangePasswordForm } from "@/entities/session";

export const SettingsPage = () => {
  const { theme, setTheme } = useTheme();
  const { t } = useTranslation();

  return (
    <div className="p-8 space-y-12">
      <div>
        <h1 className="text-3xl font-bold mb-2">{t("settings.title")}</h1>
        <p className="text-muted-foreground">{t("settings.subtitle")}</p>
      </div>

      <section className="bg-card p-6 rounded-xl border border-border shadow-sm">
        <h2 className="text-xl font-semibold mb-4">{t("settings.theme")}</h2>
        <div className="flex gap-2">
          <Button
            variant={theme === "light" ? "default" : "outline"}
            onClick={() => setTheme("light")}
          >
            {t("settings.lightTheme")}
          </Button>
          <Button
            variant={theme === "dark" ? "default" : "outline"}
            onClick={() => setTheme("dark")}
          >
            {t("settings.darkTheme")}
          </Button>
          <Button
            variant={theme === "system" ? "default" : "outline"}
            onClick={() => setTheme("system")}
          >
            {t("settings.systemTheme")}
          </Button>
        </div>
      </section>

      {/* The switcher renders nothing when the build bundles a single locale. */}
      {BUNDLED_LANGS.length > 1 && (
        <section className="bg-card p-6 rounded-xl border border-border shadow-sm">
          <h2 className="text-xl font-semibold mb-4">
            {t("settings.language")}
          </h2>
          <LanguageSwitcher className="w-full max-w-xs" />
        </section>
      )}

      <section className="bg-card p-6 rounded-xl border border-border shadow-sm">
        <h2 className="text-xl font-semibold mb-1">
          {t("settings.password.title")}
        </h2>
        <p className="text-sm text-muted-foreground mb-4">
          {t("settings.password.description")}
        </p>
        <ChangePasswordForm />
      </section>
    </div>
  );
};
