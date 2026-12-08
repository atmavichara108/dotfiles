#!/usr/bin/env python3
"""Гейт vision: изображение → факты/объекты/структура."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import model_call  # noqa: E402


def run(task, model_id):
    image = task.get("image_path", "")
    questions = task.get("questions", [])
    expected_objects = task.get("expected_objects", 0)
    expected_facts = task.get("expected_facts", [])

    if not image or not os.path.exists(image):
        return {"ok": False, "score": 0.0,
                "error": f"изображение не найдено: {image}",
                "output": "", "cost": 0.0}
    if not questions:
        return {"ok": False, "score": 0.0, "error": "нет вопросов",
                "output": "", "cost": 0.0}

    qtext = "\n".join(f"Вопрос {i+1}: {q.get('question')}"
                      for i, q in enumerate(questions))
    prompt = (
        "Посмотри на приложенное изображение. Ответь по вопросам.\n" + qtext +
        "\nВерни СТРОГО JSON: "
        '{"answers": ["...", ...], "object_count": N, "facts": ["...", ...]} '
        "без пояснений и markdown."
    )
    res = model_call.call_model(model_id, prompt, attachments=[image])
    if not res["ok"]:
        return {"ok": False, "score": 0.0, "error": res["error"],
                "output": "", "cost": 1.0}

    obj = model_call.extract_json_object(res["text"])
    if not obj:
        return {"ok": False, "score": 0.0, "error": "нет JSON",
                "output": res["text"][:300], "cost": 1.0}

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
    return {"ok": ok, "score": score, "error": err,
            "output": res["text"][:400], "cost": 1.0}
