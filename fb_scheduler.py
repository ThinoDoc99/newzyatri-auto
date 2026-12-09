import os
import os
import json
import datetime
import requests

# ================= NEWZYATRI.COM FACEBOOK PAGE CONFIG =================
FB_PAGE_ID = os.environ.get("FB_PAGE_ID", "")
FB_PAGE_ACCESS_TOKEN = "EAATDZBtms32UBTLMZAghazJFB5hjpxeZCqMxKdZCbBXn2cZB6KW2WbHfQ0iOJ6s7USRL3YCXMToSwI4WuFvp0rZCsaqfrVHtyDEt1BuZCCpWkESvO3thF3ub6InnKVJhOGZBX6t4imT6gd4SFJTZA6wn7DDHuCG7pDTGShHUz22ZCnJ5Gs0rN9vhM3FpCvxEZBd3LNQzg7J"

def upload_unpublished_photo(image_path, page_id=FB_PAGE_ID, token=FB_PAGE_ACCESS_TOKEN):
    photo_url = f"https://graph.facebook.com/v21.0/{page_id}/photos"
    with open(image_path, "rb") as img_file:
        resp = requests.post(
            photo_url,
            data={"published": "false", "access_token": token},
            files={"source": img_file},
            timeout=35
        ).json()
    return resp.get("id"), resp.get("error", {}).get("message", str(resp))

def publish_facebook_single_post(image_path, caption, page_id=FB_PAGE_ID, token=FB_PAGE_ACCESS_TOKEN):
    """Publishes a single photo post immediately to the Facebook Page."""
    if not os.path.exists(image_path):
        return False, f"Image missing: {image_path}"
    try:
        photo_id, err = upload_unpublished_photo(image_path, page_id, token)
        if not photo_id:
            return False, f"FB Photo Upload Failed: {err}"

        feed_url = f"https://graph.facebook.com/v21.0/{page_id}/feed"
        feed_resp = requests.post(
            feed_url,
            data={
                "message": caption,
                "attached_media[0]": json.dumps({"media_fbid": photo_id}),
                "published": "true",
                "access_token": token
            },
            timeout=35
        ).json()

        if "id" in feed_resp:
            return True, f"Published Single Post: {feed_resp['id']}"
        return False, f"FB Feed Failed: {feed_resp.get('error', {}).get('message', str(feed_resp))}"
    except Exception as e:
        return False, f"FB Error: {e}"

def publish_facebook_carousel_post(image_paths, caption, page_id=FB_PAGE_ID, token=FB_PAGE_ACCESS_TOKEN):
    """Publishes a multi-image carousel post (multiple slides attached together) to the Facebook Page."""
    valid_paths = [p for p in image_paths if os.path.exists(p)]
    if not valid_paths:
        return False, "No valid slide images found"
    try:
        payload = {
            "message": caption,
            "published": "true",
            "access_token": token
        }
        for idx, path in enumerate(valid_paths):
            photo_id, err = upload_unpublished_photo(path, page_id, token)
            if not photo_id:
                return False, f"Slide {idx+1} Upload Failed: {err}"
            payload[f"attached_media[{idx}]"] = json.dumps({"media_fbid": photo_id})

        feed_url = f"https://graph.facebook.com/v21.0/{page_id}/feed"
        feed_resp = requests.post(feed_url, data=payload, timeout=45).json()

        if "id" in feed_resp:
            return True, f"Published {len(valid_paths)}-Slide Carousel: {feed_resp['id']}"
        return False, f"FB Carousel Failed: {feed_resp.get('error', {}).get('message', str(feed_resp))}"
    except Exception as e:
        return False, f"FB Carousel Error: {e}"

def get_next_slot_timestamp(slot_index=0):
    now = datetime.datetime.now()
    preferred_hours = [10, 14, 18, 20, 22]
    target_hour = preferred_hours[slot_index % len(preferred_hours)]
    day_offset = slot_index // len(preferred_hours)

    scheduled_dt = now.replace(hour=target_hour, minute=0, second=0, microsecond=0) + datetime.timedelta(days=day_offset)
    if scheduled_dt <= now + datetime.timedelta(minutes=15):
        scheduled_dt = now + datetime.timedelta(minutes=20 + (slot_index * 45))

    return int(scheduled_dt.timestamp()), scheduled_dt.strftime("%d %b, %I:%M %p")

def schedule_facebook_photo_post(image_path, caption, slot_index=0):
    if not os.path.exists(image_path):
        return False, f"⚠️ Image file missing: {image_path}"

    unix_ts, readable_time = get_next_slot_timestamp(slot_index)

    try:
        photo_id, err_msg = upload_unpublished_photo(image_path)
        if not photo_id:
            return False, f"⚠️ FB Photo Upload Failed: {err_msg}"

        feed_url = f"https://graph.facebook.com/v21.0/{FB_PAGE_ID}/feed"
        feed_payload = {
            "message": caption,
            "attached_media[0]": json.dumps({"media_fbid": photo_id}),
            "published": "false",
            "scheduled_publish_time": unix_ts,
            "access_token": FB_PAGE_ACCESS_TOKEN
        }
        feed_resp = requests.post(feed_url, data=feed_payload, timeout=30).json()

        if "id" in feed_resp:
            return True, f"📅 FB Scheduled: {readable_time}"
        else:
            err_msg = feed_resp.get("error", {}).get("message", str(feed_resp))
            return False, f"⚠️ FB Schedule Failed: {err_msg}"
    except Exception as e:
        return False, f"⚠️ FB Network/System Error: {e}"

