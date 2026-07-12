import time
import cv2
import os
import main

if __name__ == '__main__':
    print('Capturing frame using OpenCV...')
    frame = main.capture_frame_opencv()
    if frame is None:
        # try Pi capture method
        print('OpenCV capture returned None, trying Pi capture fallback...')
        frame = main.capture_frame_pi()
    if frame is None:
        print('No frame captured. Check camera and permissions.')
        exit(1)
    # Save frame for inspection
    out_path = os.path.join(os.path.dirname(__file__), 'last_frame.jpg')
    cv2.imwrite(out_path, frame)
    print(f'Frame saved to {out_path}')
    detections = main.local_detect_objects(frame)
    print('Detections:', detections)
    print('Scene description:', main.local_scene_description(detections))
