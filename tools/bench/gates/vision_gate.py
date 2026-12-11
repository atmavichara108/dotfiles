#!/usr/bin/env python3
"""Гейт vision: изображение → факты/объекты/структура.

Если модель не принимает изображения (capabilities.input без "image"), задача
не оценивается как провал: статус `unsupported` (ERROR ≠ score 0).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import model_call  # noqa: E402


def run(task, model_id, caps=None):
    image = task.get("image_path", "")
    # Относительный путь — от корня репозитория (cwd вызова модели — песочница).
    if image and not os.path.isabs(image):
        root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.dirname(os.path.abspath(__file__)))))
        image = os.path.join(root, image)
    questions = task.get("questions", [])
    expected_objects = task.get("expected_objects", 0)
    expected_facts = task.get("expected_facts", [])

    inputs = (caps or {}).get("input") or []
    # пустой caps = возможности неизвестны; «неизвестно» ≠ «не умеет»
    if inputs and "image" not in inputs:
        return {"ok": False, "score": 0.0, "skipped": True,
                "error": "модель не принимает изображения (capabilities.input)",
                "error_kind": "unsupported", "output": "", "cost": 0.0}

    if not image or not os.path.exists(image):
        return {"ok": False, "score": 0.0,
                "error": f"изображение не найдено: {image}",
                "error_kind": "grading", "output": "", "cost": 0.0}
    if not questions:
        return {"ok": False, "score": 0.0, "error": "нет вопросов",
                "error_kind": "grading", "output": "", "cost": 0.0}

    qtext = "\n".join(f"Вопрос {i+1}: {q.get('question')}"
                      for i, q in enumerate(questions))
    prompt = (
        "Посмотри на приложенное изображение. Ответь по вопросам.\n" + qtext +
        "\nВерни СТРОГО JSON: "
        '{"answers": ["...", ...], "object_count": N, "facts": ["...", ...]} '
        "без пояснений и markdown."
    )
    res = model_call.call_model(model_id, prompt, attachments=[image])
    base = {"cost": res.get("cost", 1.0), "model_ms": res.get("model_ms"),
            "limit": res.get("limit"), "limit_text": res.get("limit_text")}
    if not res["ok"]:
        err = (res.get("error") or "").lower()
        if "does not support image" in err or "image input" in err:
            return {**base, "ok": False, "score": 0.0, "skipped": True,
                    "error": "провайдер не принимает изображения (ответ провайдера)",
                    "error_kind": "unsupported", "output": res["error"][:200]}
        return {**base, "ok": False, "score": 0.0, "error": res["error"],
                "error_kind": res.get("error_kind") or "transport", "output": ""}

    obj = model_call.extract_json_object(res["text"])
    if not obj:
        return {**base, "ok": False, "score": 0.0, "error": "нет JSON",
                "error_kind": "grading", "output": res["text"][:300]}

    answers = obj.get("answers") or []
    correct = 0
    for i, q in enumerate(questions):
        exp = str(q.get("expected_answer", "")).lower()
        ans = str(answers[i] if i < len(answers) else "").lower()
        if exp and exp in ans:
            correct += 1

    objects_ok = (int(obj.get("object_count", -1)) == expected_objects) \
        if expected_objects > 0 else True
    facts = [str(f).lower() for f in (obj.get("facts") or [])]
    facts_ok = all(ef.lower() in facts for ef in expected_facts) \
        if expected_facts else True

    ok = correct == len(questions) and objects_ok and facts_ok
    score = correct / len(questions) if questions else 0.0
    err = None
    if not ok:
        err = f"answers {correct}/{len(questions)}, objects_ok={objects_ok}, facts_ok={facts_ok}"
    return {**base, "ok": ok, "score": score, "error": err,
            "error_kind": None if ok else "grading", "output": res["text"][:400]}
