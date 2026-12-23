# LabelLens decisions

## 2026-12-22: therapeutic area and checkpoint
- Therapeutic area confirmed: type 2 diabetes.
- cp0 (Setup) complete; cp1 (Data) starts.

## 2026-12-22: answering model
- NVIDIA hosted endpoints are replaced by the Groq API free tier. Judge and backup stay on Gemini.
- This overrides the NVIDIA mentions in "LabelLens project brief.pdf" in this project.
- Groq free limits (third-party page, checked 2026-12-22): 10 requests a minute, 100 a day, 200,000 tokens a day per model on GPT-OSS and Qwen. https://luciqa.com/blog/groq-free-tier-rate-limits/
- Answering model ID: openai/gpt-oss-120b (listed by the owner's Groq key on 2026-12-22).
- Open: whether the daily cap is enough for the cp6 run. Use one answering model for all variants.