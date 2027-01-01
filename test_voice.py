"""Offline language detection, translation and tutor pipeline regressions."""
import unittest
from unittest.mock import Mock, call, patch


class VoiceTests(unittest.TestCase):
    def setUp(self):
        import voice
        self.voice = voice
        self.translator = self.enterContext(patch.object(voice, "GoogleTranslator"))
        self.translate = self.translator.return_value.translate

    def test_script_detection_and_empty_input(self):
        for text, expected in [
            ("ನಮಸ್ಕಾರ ಹೇಗಿದ್ದೀರಿ", "kannada"),
            ("नमस्ते आप कैसे हैं", "hindi"),
            ("Explain this example.", "english"),
            ("", "english"),
            (" \t\n", "english"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(self.voice.detect_language(text), expected)
        self.translator.assert_not_called()

    def test_mixed_text_uses_script_proportion_ignoring_spaces(self):
        for text, expected in [
            ("Please explain ಜ್ವರ", "kannada"),
            ("What is बुखार?", "hindi"),
            ("क" * 3 + " " + "a" * 17, "english"),  # Exactly 15 percent.
            ("ಕ" * 3 + " " * 20 + "a" * 16, "kannada"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(self.voice.detect_language(text), expected)

    def test_empty_english_and_unknown_target_bypass_translation(self):
        for text, language in [("", "hindi"), (" \n", "kannada"), ("Example", "english")]:
            self.assertEqual(self.voice.translate_to_english(text, language), text)
            self.assertEqual(self.voice.translate_to_language(text, language), text)
        self.assertEqual(self.voice.translate_to_language("Keep me", "unsupported"), "Keep me")
        self.translator.assert_not_called()

    def test_translation_error_or_empty_result_preserves_input(self):
        self.translate.side_effect = [TimeoutError(), ValueError(), None, ""]
        for _ in range(2):
            self.assertEqual(self.voice.translate_to_english("ನಮಸ್ಕಾರ", "kannada"), "ನಮಸ್ಕಾರ")
            self.assertEqual(self.voice.translate_to_language("Hello", "hindi"), "Hello")
        self.assertEqual(self.translator.call_args_list, [
            call(source="kn", target="en"), call(source="en", target="hi"),
        ] * 2)

    def test_long_answer_splits_at_sentences_and_only_failed_chunk_falls_back(self):
        first = "A" * 2100 + "."
        second = "B" * 2300 + "!"
        last = "C" * 2200 + "?"
        self.translate.side_effect = ["ಮೊದಲ", TimeoutError(), "ಕೊನೆಯ"]
        answer = self.voice.translate_to_language(" ".join([first, second, last]), "kannada")
        self.assertEqual(self.translate.call_args_list, [call(first), call(second), call(last)])
        self.assertEqual(answer, f"ಮೊದಲ {second} ಕೊನೆಯ")

    def test_oversized_unpunctuated_translation_in_both_directions(self):
        self.translate.side_effect = lambda text: text
        for translate, language, source in [
            (self.voice.translate_to_language, "kannada", "X" * 5100),
            (self.voice.translate_to_english, "hindi", "नमस्ते" * 1100),
            (self.voice.translate_to_english, "kannada", "ನಮಸ್ಕಾರ" * 1100),
        ]:
            with self.subTest(language=language, direction=translate.__name__):
                self.translate.reset_mock()
                result = translate(source, language)
                chunks = [args.args[0] for args in self.translate.call_args_list]
                self.assertGreater(len(chunks), 1)
                self.assertTrue(all(c.strip() and len(c) <= 4000 for c in chunks))
                self.assertTrue("".join(chunks) == source)
                self.assertTrue(result == source)

    def test_long_mixed_translation_preserves_whitespace_and_fallback_text(self):
        source = "  नमस्ते।\n" + "ಅ" * 5300 + "  word\t" + " " * 5100 + "hello!  "
        self.translate.side_effect = TimeoutError()
        result = self.voice.translate_to_language(source, "hindi")
        chunks = [args.args[0] for args in self.translate.call_args_list]
        self.assertTrue(all(c.strip() and len(c) <= 4000 for c in chunks))
        self.assertTrue(result == source)

    def test_configured_limit_prefers_words_and_preserves_indic_clusters(self):
        self.translate.side_effect = lambda text: text
        with patch.object(self.voice, "TRANSLATION_LIMIT", 8):
            for source, expected in [
                ("one two three", ["one two", "three"]),
                ("abcdefgकिabc", ["abcdefg", "किabc"]),
                ("abcdefgಕಿabc", ["abcdefg", "ಕಿabc"]),
                ("12345678", ["12345678"]),
            ]:
                with self.subTest(source=source):
                    self.translate.reset_mock()
                    self.assertEqual(self.voice.translate_to_language(source, "hindi"), source)
                    self.assertEqual(self.translate.call_args_list, [call(chunk) for chunk in expected])

    def test_auto_detection_translates_round_trip_with_one_tutor_call(self):
        tutor = Mock()
        create = tutor.chat.completions.create
        create.return_value.choices = [Mock()]
        create.return_value.choices[0].message.content = "  Example answer  "
        self.translate.side_effect = ["Example question", "उदाहरण उत्तर"]
        result = self.voice.get_medical_response_in_language(
            "उदाहरण प्रश्न", "auto", groq_client=tutor
        )
        self.assertEqual(result, {
            "detected_language": "hindi", "english_question": "Example question",
            "english_response": "Example answer", "response": "उदाहरण उत्तर",
        })
        self.assertEqual(self.translator.call_args_list, [
            call(source="hi", target="en"), call(source="en", target="hi"),
        ])
        create.assert_called_once()
        self.assertEqual(create.call_args.kwargs["messages"][-1],
                         {"role": "user", "content": "Example question"})

    def test_missing_tutor_does_not_send_question_for_translation(self):
        result = self.voice.get_medical_response_in_language("ಪ್ರಶ್ನೆ", "kannada", groq_client=None)
        self.assertEqual(result["english_response"], "")
        self.assertIn("GROQ_API_KEY", result["response"])
        self.translator.assert_not_called()

    def test_unexpected_tutor_failure_is_sanitized(self):
        tutor = Mock()
        tutor.chat.completions.create.side_effect = RuntimeError("synthetic provider detail")
        with self.assertRaisesRegex(RuntimeError, r"^Tutor service unavailable\.$"):
            self.voice.get_medical_response_in_language("Example", "english", groq_client=tutor)
        self.translator.assert_not_called()
