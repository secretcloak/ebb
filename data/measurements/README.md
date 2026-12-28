# Published measurements

Both files hold points read from the vector figures in R. Vercellino and others (2026),
[arXiv:2604.07345](https://arxiv.org/abs/2604.07345), which is shared under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). They describe one server with four NVIDIA
H100 SXM GPUs running Llama 3 70B in vLLM. Power is for the whole server, in kilowatts.

- `h100-llama70b-offline.csv`, from figure 9: all prompts sent at once. Average power, and the time until
  the last answer.
- `h100-llama70b-online.csv`, from figures 11 and 12: 1,000 prompts sent at a given average rate.
  Throughput and average response time for each data set, and power and time for both together.
