#utils/helper/decryption.py
import base64
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad
import os

def get_aes_key(debug=False):
    key = os.getenv("DB_ENCRYPTION_KEY")
    if debug:
        print("DB_ENCRYPTION_KEY loaded:", key)
    if not key:
        raise Exception("DB_ENCRYPTION_KEY not set in environment variables")
    if len(key) not in (16, 24, 32):
        raise Exception("DB_ENCRYPTION_KEY must be 16, 24, or 32 characters/bytes")
    return key.encode()

def decrypt_aes(ciphertext_b64: str, debug=False) -> str:
    key = get_aes_key(debug=debug)
    try:
        raw = base64.b64decode(ciphertext_b64)
        cipher = AES.new(key, AES.MODE_ECB)
        decrypted = unpad(cipher.decrypt(raw), AES.block_size)
        if debug:
            print("Decrypted value:", decrypted.decode())
        return decrypted.decode()
    except Exception as e:
        raise Exception(f"Decryption failed: {e}")

def encrypt_aes(plaintext: str, debug=False) -> str:
    key = get_aes_key(debug=debug)
    try:
        cipher = AES.new(key, AES.MODE_ECB)
        padded = pad(plaintext.encode(), AES.block_size)
        encrypted = cipher.encrypt(padded)
        result = base64.b64encode(encrypted).decode()
        if debug:
            print("Encrypted value (base64):", result)
        return result
    except Exception as e:
        raise Exception(f"Encryption failed: {e}")

# --- Optional test code ---
if __name__ == "__main__":
    import sys
    # DEBUG: print key and test round-trip
    print("Testing AES encryption/decryption round-trip:")
    key = os.getenv("DB_ENCRYPTION_KEY")
    print("Loaded key:", key)
    sample = "test_user"
    enc = encrypt_aes(sample, debug=True)
    dec = decrypt_aes(enc, debug=True)
    assert dec == sample
    print("Round-trip success! Original:", sample, "Encrypted:", enc, "Decrypted:", dec)
