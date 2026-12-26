"""The three functions of flash-attn that nano-vllm-voxcpm calls, on Windows.

flash-attn publishes no wheel for Windows. This module is installed under its name in the
Windows engine (``fullcast engine install``), so that the engine's own files import it unchanged,
and answers with PyTorch's ``scaled_dot_product_attention``: the same attention, another kernel.
It holds nothing of flash-attn's code. Only what the engine calls is here:

- ``flash_attn_varlen_func``: the prompts, one after the other in one tensor, their keys and
  values read from the paged cache when a ``block_table`` is given;
- ``flash_attn_with_kvcache``: one new position per sequence, over its pages of the cache. Its
  shapes depend on the batch only, never on the values, so it can be captured in a CUDA graph;
- ``flash_attn_func``: whole sequences, no cache.
"""

import torch
import torch.nn.functional as F

__version__ = "0+fullcast.sdpa"


def _attend(q, k, v, scale, mask=None, causal=False):
    """q (batch, length, heads, size), k and v (batch, seen, key heads, size), as q."""
    if k.size(2) != q.size(2):  # grouped queries: each key head serves several
        shared = q.size(2) // k.size(2)
        k, v = k.repeat_interleave(shared, dim=2), v.repeat_interleave(shared, dim=2)
    out = F.scaled_dot_product_attention(
        q.transpose(1, 2),
        k.transpose(1, 2),
        v.transpose(1, 2),
        attn_mask=mask,
        is_causal=causal,
        scale=scale,
    )
    return out.transpose(1, 2).contiguous()


def flash_attn_func(q, k, v, softmax_scale=None, causal=False):
    return _attend(q, k, v, softmax_scale, causal=causal)


def flash_attn_varlen_func(
    q,
    k,
    v,
    cu_seqlens_q,
    cu_seqlens_k,
    max_seqlen_q,
    max_seqlen_k,
    softmax_scale=None,
    causal=False,
    block_table=None,
):
    ends_q, ends_k = cu_seqlens_q.tolist(), cu_seqlens_k.tolist()
    outs = []
    for i in range(len(ends_q) - 1):
        qi = q[ends_q[i] : ends_q[i + 1]].unsqueeze(0)
        seen = ends_k[i + 1] - ends_k[i]
        if block_table is None:
            ki, vi = k[ends_k[i] : ends_k[i + 1]], v[ends_k[i] : ends_k[i + 1]]
        else:
            blocks = block_table[i, : -(-seen // k.size(1))].long()
            ki = k[blocks].flatten(0, 1)[:seen]
            vi = v[blocks].flatten(0, 1)[:seen]
        length = qi.size(1)
        mask = None
        if causal and length != seen:
            # the queries are the last positions of the keys (the first ones came from the
            # prefix cache): a triangle aligned on the bottom right
            mask = torch.ones(length, seen, dtype=torch.bool, device=q.device).tril(seen - length)
        attended = _attend(
            qi, ki.unsqueeze(0), vi.unsqueeze(0), softmax_scale, mask, causal and mask is None
        )
        outs.append(attended[0])
    return torch.cat(outs)


def flash_attn_with_kvcache(
    q, k_cache, v_cache, cache_seqlens=None, block_table=None, softmax_scale=None, causal=False
):
    if q.size(1) != 1:
        raise ValueError("one position per sequence is expected with the cache")
    blocks = block_table.clamp(min=0).long()  # an unused entry is -1: masked below
    k = k_cache[blocks].flatten(1, 2)
    v = v_cache[blocks].flatten(1, 2)
    mask = torch.arange(k.size(1), device=q.device)[None, :] < cache_seqlens[:, None]
    return _attend(q, k, v, softmax_scale, mask[:, None, None, :])
