import { useTranslation } from "react-i18next";
import { Button } from "@/shared/ui/button";

export const ModelSettingsReview = ({ onReset }: { onReset: () => void }) => {
  const { t } = useTranslation();
  return (
    <div role="alert" className="space-y-2 rounded-md border border-destructive p-3 text-sm">
      <p>{t("nodeForms.agent.reviewSettings")}</p>
      <Button type="button" size="sm" variant="outline" onClick={onReset}>
        {t("nodeForms.agent.resetSettings")}
      </Button>
    </div>
  );
};
